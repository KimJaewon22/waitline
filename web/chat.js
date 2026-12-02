"use strict";

const byId = id => document.getElementById(id);
const el = (tag, text, className) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
};

const zone = "Asia/Seoul";
const timeFmt = new Intl.DateTimeFormat("ko-KR", {
  timeZone: zone, month: "long", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23"
});
const dayFmt = new Intl.DateTimeFormat("ko-KR", { timeZone: zone, year: "numeric", month: "numeric", day: "numeric" });
const numberFmt = new Intl.NumberFormat("ko-KR");
const actionLabels = {
  guide_management_page: "예약 관리 안내 열람",
  cancel_intent: "사용자가 취소 의사를 밝힘",
  user_reported_done: "사용자가 취소 완료를 보고함",
  confirmation_evidence: "취소 확인서 근거 기록"
};

let state;
let reservationId = "";
let choseReservation = false;
let pendingUpload;
let busy = false;
let sequence = 0;
let previewRevision = 0;
let clockEdited = false;
let wantedScroll = false;

function formatTime(iso, formatter = timeFmt) {
  if (!iso) return "미등록";
  const date = new Date(iso);
  return Number.isNaN(date.valueOf()) ? "시각 미확인" : formatter.format(date);
}

function clockInput(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.valueOf())) return "";
  // The input is a local datetime field. Always display Korean time regardless of browser timezone.
  return new Date(date.getTime() + 9 * 3600000).toISOString().slice(0,19);
}

function tell(text = "", fail = false) {
  for (const id of ["chat-notice", "tool-notice"]) {
    const box = byId(id);
    box.hidden = !text;
    box.textContent = text;
    box.classList.toggle("error", fail);
  }
}

async function api(path, options) {
  const response = await fetch(path, { cache: "no-store", ...options });
  let data;
  try { data = await response.json(); } catch { data = {}; }
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "서버가 요청을 처리하지 못했어요. 다시 시도해 주세요.");
  return data;
}

async function refresh(background = false) {
  if (busy) return;
  const id = ++sequence;
  try {
    const next = await api("/api/state");
    if (id !== sequence || busy) return;
    render(next);
    if (!background && next.notice) tell(next.notice);
  } catch (err) {
    if (id === sequence) {
      byId("mode").textContent = "서버 연결 확인 필요";
      tell(err instanceof TypeError ? "서버에 연결하지 못했어요. 실행 창을 확인한 뒤 새로고침해 주세요." : err.message, true);
    }
  }
}

async function mutate(path, payload, successText = "") {
  if (busy) return false;
  const oldState = state;
  busy = true;
  ++sequence;
  tell();
  setEnabled();
  byId("loading-status").textContent = "처리 중";
  wantedScroll = true;
  try {
    const form = payload instanceof FormData;
    const next = await api(path, {
      method: "POST",
      headers: form ? undefined : { "Content-Type": "application/json" },
      body: form ? payload : JSON.stringify(payload)
    });
    render(next);
    tell(next.notice || successText);
    return true;
  } catch (err) {
    tell(err instanceof TypeError ? "서버와 통신하지 못했어요. 실행 창을 확인한 뒤 다시 시도해 주세요." : err.message, true);
    return false;
  } finally {
    busy = false;
    wantedScroll = false;
    byId("loading-status").textContent = "";
    setEnabled();
    if (state && (state.actor_id !== oldState?.actor_id || state.room_id !== oldState?.room_id)) {
      byId("message").value = "";
      updatePreviews();
    }
  }
}

function selected() {
  return state?.reservations.find(item => item.id === reservationId);
}

function setEnabled() {
  for (const control of document.querySelectorAll(
    "#rooms button, #reservation, #refresh, #message, #attach, #send, #list-reservations, #save-draft, #previews button, " +
    "[data-action], #go-to-room, #next-actions button, [data-query], #confirm-upload, #pending button, #test-actor, #test-clock, #clock-form button, #inject-event, #reset"
  )) control.disabled = !state || busy;
  if (!state || busy) {
    if (!state) byId("refresh").disabled = false;
    return;
  }
  byId("inject-event").disabled = state.actor_id !== "u_user" || state.room_id != null;
  byId("reservation").disabled = !state.reservations.length;
  const item = selected();
  const managedHere = (item?.location?.room_id || null) === state.room_id;
  for (const control of document.querySelectorAll("[data-action], #confirm-upload")) {
    control.disabled = !item || item.owner_id !== state.actor_id || !managedHere;
  }
  byId("go-to-room").disabled = false;
}

function same(a, b) { return JSON.stringify(a) === JSON.stringify(b); }

function roomLabel(roomId) {
  if (!roomId) return "개인 채팅";
  return state.rooms.find(room => room.id === roomId)?.name || roomId;
}

function locationLabel(location) {
  if (location?.kind === "room") return roomLabel(location.room_id);
  return location?.kind === "unassigned" ? "분류 대기" : "개인 예약";
}

function option(value, label) {
  const node = el("option", label);
  node.value = value;
  return node;
}

function renderRooms() {
  const nav = byId("rooms");
  nav.replaceChildren();
  for (const room of [{id:null, name:"개인 채팅"}, ...state.rooms]) {
    const btn = el("button");
    const avatar = el("span", Array.from(room.name)[0], "avatar");
    avatar.setAttribute("aria-hidden", "true");
    btn.append(avatar, el("span", room.name));
    btn.type = "button";
    btn.setAttribute("aria-current", String(room.id === state.room_id));
    btn.addEventListener("click", () => {
      if (room.id !== state.room_id) mutate("/api/room", { room_id: room.id });
    });
    nav.append(btn);
  }
  byId("room-title").textContent = roomLabel(state.room_id);
}

function card(reservation, compact = false) {
  const item = el("article", undefined, "card");
  item.append(el("small", (reservation.id || "") + " · " + locationLabel(reservation.location), "ref"),
              el("h3", reservation.name));
  const data = el("dl");
  const row = (title, value) => data.append(el("dt", title), el("dd", value));
  const dates = formatTime(reservation.use_date, dayFmt) +
    (reservation.use_end_date ? " ~ " + formatTime(reservation.use_end_date, dayFmt) : "");
  row("이용일", dates);
  // 대화 속 카드는 비어 있는 항목을 한 줄로 묶는다. 전체 항목은 오른쪽 상세에서 본다.
  const missing = [];
  if (!compact || reservation.party_size != null) row("예약 인원", reservation.party_size == null ? "미등록" : numberFmt.format(reservation.party_size) + "명");
  else missing.push("인원");
  if (!compact || reservation.amount_krw != null) row("결제 금액", reservation.amount_krw == null ? "미등록" : numberFmt.format(reservation.amount_krw) + "원");
  else missing.push("금액");
  if (missing.length) {
    row("미등록", missing.join(" · "));
    data.lastChild.className = "unset";
    data.lastChild.previousSibling.className = "unset";
  }
  const cutoff = (reservation.policy?.cancel || []).find(tier => tier.is_free ?? (tier.fee_krw === 0 || tier.fee_percent === 0))?.deadline || reservation.free_cancel_before;
  if (cutoff) {
    row("무료 취소", formatTime(cutoff) + " 전까지");
    data.lastChild.className = "deadline";
    data.lastChild.previousSibling.className = "deadline";
  }
  if (reservation.min_participants) row("최소 참여", reservation.min_participants + "명");
  if (reservation.arrival_deadline) row("도착 마감", formatTime(reservation.arrival_deadline));
  item.append(data);
  return item;
}

function detailBlock(label, data) {
  const details = el("details", undefined, "record-detail");
  const value = typeof data === "string" ? data : JSON.stringify(data, null, 2);
  details.append(el("summary", label), el("pre", value));
  return details;
}

function renderMessage(msg) {
  const userMessage = msg.kind === "user";
  const mine = userMessage && (!msg.actor_id || msg.actor_id === state.actor_id);
  const node = el("div", undefined, "message" + (mine ? " mine" : msg.kind === "notice" ? " notice" : ""));
  let author;
  if (userMessage) {
    author = mine ? "나" : (state.actors.find(item => item.id === msg.actor_id)?.name || "방 멤버");
  } else {
    author = msg.kind === "notice" ? "알림" : "예약 도우미";
    if (msg.source) author += " · " + msg.source;
  }
  node.dataset.author = author;
  node.append(el("p", author, "message-author"));
  if (msg.text) node.append(el("p", msg.text, "bubble"));
  if (msg.card?.use_date && msg.card.name) {
    node.append(card(msg.card, true));
  } else if (!userMessage && msg.card_type && msg.card_type !== "message" && msg.payload) {
    if (msg.payload.message && msg.payload.message !== msg.text && typeof msg.payload.message === "string") {
      node.append(el("p", msg.payload.message, "bubble"));
    }
    const values = Object.entries(msg.payload).filter(([key]) =>
      !["sender", "source", "actor_id", "text", "label", "message"].includes(key));
    if (values.length) {
      const box = el("div", undefined, "card");
      const reasoning = msg.payload.reasoning;
      if (reasoning) {
        box.append(el("strong", "판단 근거"));
        if (Array.isArray(reasoning) && reasoning.every(reason => typeof reason === "string")) {
          const reasons = el("ul");
          for (const reason of reasoning) reasons.append(el("li", reason));
          box.append(reasons);
        } else if (typeof reasoning === "string") {
          box.append(el("p", reasoning));
        } else {
          box.append(detailBlock("근거 데이터", reasoning));
        }
      }
      const fields = Object.fromEntries(values.filter(([key]) => key !== "reasoning"));
      if (Object.keys(fields).length) box.append(detailBlock("도구 결과 보기", fields));
      node.append(box);
    }
  }
  return node;
}

function renderMessages(previous, roomChanged) {
  const log = byId("messages");
  const nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
  const before = previous?.messages || [];
  const canAppend = !roomChanged && before.length > 0 && before.length <= state.messages.length &&
    before.every((msg, i) => same(msg, state.messages[i]));
  if (!canAppend) log.replaceChildren();
  if (!state.messages.length) {
    log.append(el("p", "예약 이름을 입력하거나, 아래 버튼으로 예약 목록을 확인하세요.", "empty"));
  } else {
    const from = canAppend ? before.length : 0;
    for (const msg of state.messages.slice(from)) log.append(renderMessage(msg));
    // 같은 사람이 이어서 보낸 메시지는 이름 줄을 시각적으로 생략한다.
    const nodes = Array.from(log.children);
    for (let i = Math.max(from, 1); i < nodes.length; i++) {
      const prev = nodes[i - 1], cur = nodes[i];
      cur.classList.toggle("cont", !!cur.dataset.author && prev.dataset.author === cur.dataset.author &&
        prev.classList.contains("mine") === cur.classList.contains("mine"));
    }
  }
  if (roomChanged || wantedScroll || nearBottom) log.scrollTop = log.scrollHeight;
}

function renderHistory() {
  const list = byId("history");
  list.replaceChildren();
  const records = state.actions.filter(record => record.reservation_id === reservationId);
  if (!records.length) {
    list.append(el("li", "아직 기록이 없습니다.", "subtle"));
    return;
  }
  for (const record of records) {
    const row = el("li", actionLabels[record.kind] || record.kind);
    row.append(el("small", formatTime(record.recorded_at)));
    const evidence = typeof record.evidence === "string" ? record.evidence : record.evidence?.evidence;
    if (evidence || record.note) row.append(el("small", evidence || record.note));
    list.append(row);
  }
}

function renderNextActions() {
  const box = byId("next-actions");
  box.replaceChildren();
  const suggestions = state.next_actions?.[reservationId];
  const notes = suggestions?.notes || [];
  const pending = state.room_id ? suggestions?.pending || [] : [];
  box.hidden = !notes.length && !pending.length;
  if (box.hidden) return;
  box.append(el("h3", "다음 행동"));
  for (const note of notes) box.append(el("p", note));
  if (pending.length) {
    const actions = el("div", undefined, "actions-inline");
    for (const person of pending) {
      const button = el("button", person.name + "에게 응답 요청", "button");
      button.type = "button";
      button.addEventListener("click", () => mutate("/api/request-reply", {
        reservation_id: reservationId, target_id: person.id
      }));
      actions.append(button);
    }
    box.append(actions);
  }
}

function renderReservations(rebuild = false) {
  const select = byId("reservation");
  if (!selected()) reservationId = state.reservations[0]?.id || "";
  if (rebuild) {
    select.replaceChildren();
    const groups = new Map();
    for (const reservation of state.reservations) {
      let parent = select;
      if (state.room_id == null) {
        const scope = locationLabel(reservation.location);
        if (!groups.has(scope)) {
          const group = el("optgroup");
          group.label = scope;
          groups.set(scope, group);
          select.append(group);
        }
        parent = groups.get(scope);
      }
      parent.append(option(reservation.id, reservation.name + " · " + reservation.id));
    }
    if (!state.reservations.length) select.append(option("", "예약 없음"));
    byId("reservation-count").textContent = state.reservations.length + "건";
  }
  select.value = reservationId;
  const item = selected();
  byId("reservation-detail").replaceChildren(...(item ? [card(item)] : [el("p", "이 방에 표시할 예약이 없습니다.", "empty")]));
  byId("manage").hidden = !item;
  byId("calc-actions").hidden = !item;
  const guidance = byId("management-guide");
  if (guidance.dataset.rid !== reservationId) guidance.hidden = true;
  const wrongOwner = item && item.owner_id !== state.actor_id;
  const differentRoom = item && (item.location.room_id || null) !== state.room_id;
  const access = byId("action-access");
  access.hidden = !item || (!wrongOwner && !differentRoom);
  access.textContent = wrongOwner ? "예약 소유자만 처리 이력을 기록할 수 있습니다." :
    differentRoom ? roomLabel(item.location.room_id) + "에서 처리할 수 있습니다." : "";
  byId("go-to-room").hidden = !item || !differentRoom;
  byId("delivery").hidden = !item;
  if (item) byId("ics-one").href = "/api/calendar/" + encodeURIComponent(item.id) + ".ics";
  renderHistory();
  renderNextActions();
  setEnabled();
}

function renderPending() {
  const container = byId("pending");
  container.replaceChildren();
  if (state.room_id != null || state.test_mode === false) return;
  for (const pending of state.pending) {
    const box = el("div");
    box.append(el("strong", pending.name + " · 저장 위치 선택"));
    const choices = el("div", undefined, "actions-inline");
    for (const room of [{id: null, name:"개인 예약"}, ...state.rooms]) {
      const button = el("button", room.name, "button");
      button.type = "button";
      button.addEventListener("click", () => mutate("/api/place", { reservation_id: pending.id, room_id: room.id }));
      choices.append(button);
    }
    box.append(choices);
    container.append(box);
  }
}

const openBasis = new Set();  // 다시 그려도 사용자가 펼친 근거 카드는 유지

// 계산 근거: 입력 -> 규칙 -> 결과를 단계별 카드(타임라인)로. 색이 아니라 글머리 제목으로 구분한다.
function basisBlock(entry, key) {
  const steps = entry.basis || [];
  const details = el("details", undefined, "basis");
  details.open = openBasis.has(key);
  details.addEventListener("toggle", () => details.open ? openBasis.add(key) : openBasis.delete(key));
  details.append(el("summary", "계산 근거 " + steps.length + "단계"));
  const timeline = el("ol", undefined, "basis-steps");
  steps.forEach((step, index) => {
    const item = el("li", undefined, "basis-step");
    item.append(el("strong", (index + 1) + ". " + step.title, "basis-title"));
    const flow = el("dl", undefined, "basis-flow");
    flow.append(el("dt", "입력"));
    const inputs = el("dd");
    if (step.inputs?.length) {
      const list = el("ul");
      step.inputs.forEach(text => list.append(el("li", text)));
      inputs.append(list);
    } else inputs.textContent = "없음";
    flow.append(inputs, el("dt", "규칙"), el("dd", step.rule || "없음"), el("dt", "결과"), el("dd", step.result || "없음", "basis-result"));
    item.append(flow);
    timeline.append(item);
  });
  details.append(timeline);
  return details;
}

function renderLogs() {
  const list = byId("logs");
  list.replaceChildren();
  byId("log-count").textContent = state.logs.length + "건";
  if (!state.logs.length) list.append(el("li", "표시할 실행 내역이 없습니다.", "subtle"));
  const total = state.logs.length;
  [...state.logs].reverse().forEach((entry, position) => {
    const item = el("li", (entry.ok ? "성공" : "실패") + " · " + entry.tool);
    item.append(el("small", formatTime(entry.at) + (entry.input_summary ? " · " + entry.input_summary : "")));
    if (entry.error) item.append(el("small", entry.error));
    if (entry.before || entry.after || entry.sources?.length) {
      const fields = {};
      if (entry.before) fields["변경 전"] = entry.before;
      if (entry.after) fields["변경 후"] = entry.after;
      if (entry.sources?.length) fields["정보 출처"] = entry.sources;
      item.append(detailBlock("상태와 출처", fields));
    }
    if (entry.basis?.length) item.append(basisBlock(entry, entry.at + "|" + entry.tool + "|" + (total - position)));
    list.append(item);
  });
}

function render(next) {
  const previous = state;
  state = next;
  const changedRoom = !previous || previous.actor_id !== next.actor_id || previous.room_id !== next.room_id;
  byId("draft-panel").hidden = !next.draft;
  byId("draft-title").textContent = next.draft ? next.draft.name + " · 추출한 예약 초안" : "";
  byId("open-tools").hidden = next.test_mode === false;
  if (next.test_mode === false && byId("tools").open) byId("tools").close();
  byId("mode").textContent = next.agent_connected ? "에이전트 주소 설정됨" : "로컬 시연 · AI 연결 전";
  if (changedRoom || !same(previous.rooms, next.rooms)) renderRooms();
  if (!previous || !same(previous.actors, next.actors)) {
    byId("test-actor").replaceChildren(...next.actors.map(user => option(user.id, user.name)));
  }
  byId("test-actor").value = next.actor_id;
  byId("actor-name").textContent = next.actors.find(user => user.id === next.actor_id)?.name || next.actor_id;
  byId("room-context").textContent = byId("actor-name").textContent + " · 예약 채팅";
  if (!clockEdited || !byId("tools").open) byId("test-clock").value = clockInput(next.now);
  byId("current-clock").textContent = "현재 시각 " + formatTime(next.now) + " (한국 시간)";
  if (changedRoom || !same(previous.messages, next.messages)) renderMessages(previous, changedRoom);
  if (changedRoom || !same(previous.reservations, next.reservations)) {
    if (changedRoom) {
      reservationId = ""; choseReservation = false;
      byId("management-guide").hidden = true;
      delete byId("management-guide").dataset.rid;
    }
    renderReservations(true);
    updatePreviews();
  } else {
    if (!same(previous.actions, next.actions)) renderHistory();
    if (!same(previous.next_actions, next.next_actions)) renderNextActions();
  }
  if (changedRoom || !same(previous.pending, next.pending) || !same(previous.rooms, next.rooms)) renderPending();
  if (changedRoom || !same(previous.logs, next.logs)) renderLogs();
  setEnabled();
}

async function updatePreviews() {
  const revision = ++previewRevision;
  const list = byId("previews");
  list.replaceChildren();
  const text = byId("message").value.trim();
  list.hidden = true;
  if (!state || !text) return;
  let found;
  try {
    const response = await fetch("/api/preview/chat", {method: "POST",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify({text})});
    if (!response.ok) return;
    found = (await response.json()).candidates || [];
  } catch (_) {
    return;
  }
  if (revision !== previewRevision) return;
  list.hidden = found.length === 0;
  for (const item of found) {
    const button = el("button", [item.name, formatTime(item.use_date, dayFmt), item.vendor, locationLabel(item.location)].filter(Boolean).join(" · "));
    button.type = "button";
    button.addEventListener("click", async () => {
      reservationId = item.id;
      choseReservation = true;
      renderReservations();
      if (await mutate("/api/chat", {text: item.name + " 보여줘", reservation_id: item.id})) {
        byId("message").value = "";
        updatePreviews();
      }
      byId("message").focus();
    });
    list.append(button);
  }
}

function pickFile(purpose) {
  if (!state || busy) return;
  pendingUpload = { actor: state.actor_id, room: state.room_id, purpose, reservation: purpose === "confirmation" ? reservationId : "" };
  const picker = byId("upload");
  picker.value = "";
  picker.click();
}

byId("upload").addEventListener("change", async (event) => {
  const file = event.target.files[0], context = pendingUpload;
  pendingUpload = null;
  if (!file || !context) return;
  if (context.actor !== state.actor_id || context.room !== state.room_id) {
    tell("사용자나 채팅방이 바뀌었습니다. 현재 방에서 파일을 다시 선택해 주세요.", true);
    return;
  }
  const upload = new FormData();
  upload.set("file", file);
  upload.set("purpose", context.purpose);
  if (context.reservation) upload.set("reservation_id", context.reservation);
  await mutate("/api/upload", upload);
});

byId("chat-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = byId("message"), text = input.value.trim();
  if (!text || busy) return;
  const compact = text.replace(/\s+/g, "");
  const named = state.reservations.filter(item => compact.includes(item.name.replace(/\s+/g, "")));
  const useSelection = !named.length || (choseReservation && named.some(item => item.id === reservationId));
  if (await mutate("/api/chat", {text, ...(useSelection && reservationId ? {reservation_id: reservationId} : {})})) {
    input.value = "";
    updatePreviews();
  }
  input.focus();
});
byId("message").addEventListener("input", updatePreviews);
byId("message").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    byId("chat-form").requestSubmit();
  }
});
byId("attach").addEventListener("click", () => pickFile("reservation"));
byId("save-draft").addEventListener("click", () => mutate("/api/save-draft", {}));
byId("confirm-upload").addEventListener("click", () => pickFile("confirmation"));
byId("list-reservations").addEventListener("click", () => mutate("/api/chat", {text: "전체 예약 보여줘"}));
byId("reservation").addEventListener("change", event => {
  reservationId = event.target.value;
  choseReservation = true;
  renderReservations();
});
for (const button of document.querySelectorAll("[data-query]")) {
  button.addEventListener("click", () => {
    if (reservationId) mutate("/api/chat", {reservation_id: reservationId, text: button.dataset.query});
  });
}
function openManagementGuide(rid) {
  const item = selected();
  if (!item || item.id !== rid) return;
  const guide = byId("management-guide");
  guide.dataset.rid = rid;
  guide.replaceChildren(el("h3", item.name + " 관리 안내"));
  let url;
  try { url = new URL(item.management_url || state.management_url); } catch { /* Optional field. */ }
  if (url?.protocol === "https:" && !url.username && !url.password) {
    const link = el("a", "업체 예약 관리 열기");
    link.href = url.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    guide.append(link);
  } else {
    guide.append(el("p", "이 테스트 예약에는 업체 관리 주소가 없습니다. 실제 예약을 관리할 때는 예약 확인서의 업체 연락처나 관리 페이지를 이용하세요."));
  }
  guide.append(el("p", "직접 취소를 마치면 ‘취소했다고 보고’를 누르고, 받은 확인서를 첨부하세요."));
  guide.hidden = false;
}

byId("go-to-room").addEventListener("click", async () => {
  const item = selected();
  if (!item || !item.location.room_id) return;
  if (await mutate("/api/room", {room_id: item.location.room_id})) {
    reservationId = item.id;
    choseReservation = true;
    renderReservations();
  }
});
for (const button of document.querySelectorAll("[data-action]")) {
  button.addEventListener("click", async () => {
    const rid = reservationId, kind = button.dataset.action;
    if (rid && await mutate("/api/actions", {reservation_id: rid, kind}) && kind === "guide_management_page") {
      openManagementGuide(rid);
    }
  });
}
byId("refresh").addEventListener("click", () => { tell(); refresh(); });

async function loadFixtures() {
  const list = byId("fixtures");
  try {
    const result = await api("/api/fixtures");
    list.replaceChildren();
    for (const file of result.files) {
      const url = new URL(file.url, location.origin);
      if (url.origin !== location.origin || !url.pathname.startsWith("/api/fixture")) continue;
      const node = el("li"), link = el("a", file.label);
      link.href = url.href;
      link.download = "";
      node.append(link);
      list.append(node);
    }
    if (!list.childElementCount) list.append(el("li", "현재 다운로드할 파일이 없습니다.", "subtle"));
  } catch {
    list.replaceChildren(el("li", "테스트 파일을 불러오지 못했습니다. 도구를 다시 열어 주세요.", "subtle"));
  }
}
byId("open-tools").addEventListener("click", () => {
  byId("tools").showModal();
  loadFixtures();
});
byId("close-tools").addEventListener("click", () => byId("tools").close());
byId("tools").addEventListener("close", () => { clockEdited = false; });
byId("test-actor").addEventListener("change", async event => {
  const id = event.target.value;
  if (await mutate("/api/test/switch-user", {actor_id: id}, "테스트 사용자를 전환했습니다.")) return;
  if (state) event.target.value = state.actor_id;
});
byId("test-clock").addEventListener("input", () => { clockEdited = true; });
byId("clock-form").addEventListener("submit", async event => {
  event.preventDefault();
  const at = byId("test-clock").value;
  if (at && await mutate("/api/test/set-clock", {at})) {
    clockEdited = false;
    byId("test-clock").value = clockInput(state.now);
  }
});
byId("inject-event").addEventListener("click", () => mutate("/api/test/inject-event", {}, "모의 수신 요청을 처리했습니다."));
byId("reset").addEventListener("click", async () => {
  if (!confirm("시연 중 기록한 내용과 변경 사항을 지우고 초기 상태로 돌아갈까요?")) return;
  if (await mutate("/api/test/reset", {}, "초기 예약과 기준 시각을 복원했습니다.")) {
    clockEdited = false;
    byId("test-clock").value = clockInput(state.now);
    byId("management-guide").hidden = true;
    delete byId("management-guide").dataset.rid;
    byId("message").value = "";
    updatePreviews();
  }
});
setEnabled();
refresh();
setInterval(() => { if (!document.hidden && !busy) refresh(true); }, 8000);
