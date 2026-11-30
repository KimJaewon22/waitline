# Store integration contract

The store owns the SQLite file selected by `db.init_db(path)`. The test reset
calls `db.reset_to_seed()`; production must not call the reset. Schema creation
is idempotent. Run the scheduler in a separate process with
`python -m mcp_server.store.scheduler` and the same working directory/DB path.

## F09 event handoff

The event parser or receiver should pass its validated `Reservation` draft to
`store.tools.persist_mock_event(actor_id, draft)`. The draft must be owned by
the receiving account, have `location.kind=unassigned`, and carry a simulated
event source. This call is idempotent by event ID. It leaves the reservation
private. After the user chooses a room, call the existing MCP
`move_reservation` with the stored ID and selected `to_room_id`. The receiver,
private selection message, and web rendering remain outside `store`.

## F10 and F14 lookup

The MCP `list_reservations` handler returns only reservations visible in the
current chat context. In a personal chat it returns the user's accessible
personal and room reservations. In a room it returns only that room's shared
reservations. `store.tools.search_reservations(actor_id, query, room_id)` is a
read-only adapter for name preview. Its result retains ID, date, vendor and
location; the caller must request selection if more than one candidate matches.
No reservation is changed by search. A dedicated MCP name-search tool needs a
contract addition by the contract owner.

The current contract passes `actor_id` into each MCP tool. The web MCP route
checks it against the HttpOnly demo session and selected room. A separately
deployed agent must use the configured `BE_MCP_TOKEN` and bind user identity
in its own trusted session. The store checks owner and room memberships, but
the standalone stdio MCP process has no user authentication of its own.

## F16 alerts and calculation

`create_wait_task` saves the reservation, target, room and check time. The
scheduler reads current attendance and creates one durable
`notification_outbox` row per task when due. This is pending delivery, not a
sent notification. The chat owner should call `pending_notifications()`, then
`prepare_notification_delivery(key)` immediately before an idempotent send to
the room, then `acknowledge_notification_delivery(key)` only after success.
Preparation rechecks reply, location, and the current deadline. In team DB
mode, the web app delivers pending rows through the merged chat service and
acknowledges them only after delivery. The local demo mode keeps its own chat
state and does not consume this outbox.

`db.reset_to_seed()` installs `StoreDataSource` in the existing calculation
engine interface, so calculations after an attendance or move see live DB
values. MCP server startup installs this adapter in team mode; local demo mode
uses its seed-backed calculator. The scheduler process uses the same DB path.

The test clock is per process. In team mode the web `set_clock` saves it with
`db.save_clock_override()`, and `db.reset_to_seed()` saves the base time. The
separate scheduler process calls `scheduler.sync_clock()` before every tick, so it
follows the web test time; with no saved value it uses real time.

A task whose run raises is stored as `FAILED` with the error in its payload, and
`run_due_wait_tasks` returns `ok=False`. Other due tasks still run. Use
`retry_wait_task` to run a failed task again. Reminder deadlines come from the
calculation engine (`calc_deadlines`) and use the data source `buffer_minutes`.

`record_attendance` lets only the user confirm yes/no. Another trip member may
relay a new `expected_reply_at` while the answer is still pending; the record
keeps `recorded_by` and `relayed`.

Recording `ActionKind.CONFIRMATION_EVIDENCE` alone does not end tasks. After a
trusted component verifies a real image/PDF confirmation, it may call the
backend-only `end_tasks_after_verified_cancellation(action_id)`. This function
is not an MCP tool. A cancel intention, user report, or unverified PDF claim
cannot close the wait. Document verification is outside this module.
