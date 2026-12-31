# Cashier POS · Phase 1

## Live orders and cashier access update

The register starts on Live orders with billing and payment collection in the same workspace. History groups closed bills and transaction allocations. These remain distinct queries because a bill can have multiple payment methods and a payment can cover multiple bills.

Migration `0017_cashier_workspace_permissions` adds three account flags. Restaurant admins set these under Cashiers. Existing cashier accounts keep the table view. Menu writes and staff-entered rounds require explicit permission. The register returns the effective flags and checks them on each refresh.

| Cashier account flag | Register flag | Effect |
| --- | --- | --- |
| `can_view_tables` | `view_tables` | List and inspect table occupancy. Transfers require both this flag and `can_transfer`. |
| `can_add_products` | `add_products` | Add or edit products through the cashier product serializer. Deletion stays owner-only. |
| `can_add_items` | `add_items` | Read the available menu for an open bill and append a confirmed round. |

`GET /api/orders/{id}/items/` returns in-stock menu choices for the bill's restaurant, including variants and add-ons. `POST` to the same path requires a request UUID, the latest round ID and item selections with expected unit prices. The restaurant lock serializes stock and bill changes. Django verifies the existing bill, operating hours, prices, quantities and configuration, records the cashier on the event, and creates an accepted round. Retrying the same submission does not consume stock twice. Guest QR and location checks are unchanged.

The original implementation notes below describe the earlier workflow.

## Audit before implementation

The cashier is a React and Vite workspace on port 5175. StaffGate uses a rotating Django token in session storage and accepts a cashier username or email. Staff requests use the same-origin API proxy. Django restricts staff to their own restaurant. Only the owner currently transfers seats and manages cashier accounts.

The original screen polls paginated open or paid orders every five seconds. It loads served bills for combining, advances or cancels individual rounds, and records cash, UPI and card payments. CollectionForm already supports partial amounts, equal shares, selected items, mixed methods and joined tables. The restaurant controls enabled methods, partial and split payments. There is no shift, discount, tax, extra charge, bill request, service request, refund, gateway, kitchen or hardware integration.

One QR identifies a table. A guest chooses a seat. Django binds a private visit to a seat and enforces a single open order per seat. Further rounds add snapshots of server-priced items, variants and extras. The server excludes cancelled rounds, checks stock, serializes changes with the restaurant lock and appends events. The dashboard can use existing table occupancy, bills and events without creating a parallel dining session.

Collection stores restaurant-scoped request IDs and signatures. Allocation holds amounts by order and method, plus item selections. Outstanding balances and partial-payment checks are authoritative in Django. The previous UI lost the request ID when remounted and lacked lookup after an interrupted response. Cash tender, change, external references, receipt branding snapshots and a PWA were missing.

## Implementation and data changes

- [x] Audit React, Django, settings, authentication, QR visits and settlement.
- [x] Add tender details linked to existing allocations, reference uniqueness, cash/change, receipt snapshots, permissions and reconciliation. Preserve legacy records.
- [x] Extend collection requests without changing the existing order-list response. Add tenant-scoped transaction history, request lookup, daily totals and receipt access. Update Swagger.
- [x] Add a collapsible workspace, dashboard, live tables, orders, billing, payment and bill history, print layouts and device preferences.
- [x] Preserve existing splitting, combining and partial payment behavior. Require fresh review of changed bills and explicit external settlement confirmation.
- [x] Add an installable shell with static assets only. Never replay offline writes.
- [x] Test QR rounds, cash, external tender recording, concurrency, stale data, duplicate submissions, reconciliation, permissions and tenant boundaries in an isolated database.
- [x] Run frontend tests, available static checks, production builds, browser viewport checks and print checks. Record results below.

Phase 2 covers manual ordering, shifts, approvals, refunds and expanded reports. Preserve existing split features now. Phase 3 requires a separate request. No production deployment, live transactions or hardware simulation.

## Phase 1 implementation record

### Storage and settlement

Migration `restaurant.0016_cashier_pos` is additive. It follows the table QR migration. A Tender holds one method amount, validated cash received or external identifiers, and links to one or more Allocations. Change is calculated from the tender once, including combined payments. Older allocations may have no tender. No historic payment data was synthesized. Collection stores receipt details at collection time. Legacy receipts without a snapshot use the current restaurant details. A receipt preview creates an audit event, even if the operator cancels the print dialog.

The existing restaurant transaction lock coordinates order submission, collection, reconciliation and transfer. A collection can cover only distinct open bills belonging to that restaurant. The new UI confirms outstanding balances and last round IDs. Django recomputes totals, validates the payment methods, checks funded amounts and rejects under-tendered cash. Reusing a request ID with a changed payload or a different actor is a conflict. Supplied external references are normalized and unique per restaurant and method. External payment references are manually entered identifiers. There is no automatic provider verification.

A pending collection ID is journalled by restaurant and cashier before a write. No request body or payment details are saved for retry. A lost response requires an explicit check. A missing lookup is inconclusive. The operator may explicitly stop a missing request under the same restaurant lock. A StoppedCollection entry then prevents that request from posting later. Only a verified server response clears an uncertain state. Check external accounts or the physical drawer before submitting a replacement transaction. Local recovery assumes the same account, origin and browser storage. Other devices should check the transaction log.

### API changes

| Route under `/api/` | Operation |
| --- | --- |
| `register/` | GET restaurant settings, permissions, current event cursor and the cashier's totals by method for the local business date |
| `orders/` | GET paginated bills with table, seat, bill ID and payment-method filters, plus closed date ranges. Staff details include line totals and payment allocations |
| `orders/{id}/receipt/` | POST to prepare a preliminary bill or final receipt and audit the preview or reprint |
| `orders/{id}/upi-qr/` | GET a full-balance UPI QR for a payable INR bill when the owner configured a UPI address |
| `payments/` | GET paginated allocations with bill, table, seat, date and method filters |
| `collections/` | POST the existing bill and tender list. Optional fields include last_round, cash_received, reference, terminal and card_type. Older clients retain the original contract |
| `collections/{request_id}/` | GET the current outcome. POST to confirm a committed collection or permanently stop a missing request |
| `cashiers/`, `cashiers/{id}/` | Configure can_collect, can_cancel, can_transfer, can_reprint and can_view_totals |
| `restaurant/` | PATCH upi_address, receipt_registration and receipt_footer |
| `orders/{id}/transfer/` | Existing transfer is available to explicitly authorized cashiers |

Existing cashier accounts keep payment and round cancellation access. Transfer defaults off. Reprinting and personal daily totals default on. The totals permission also enables the restaurant-wide payment ledger. With it disabled the payments list contains the cashier's own allocations. The shared operational bill view still shows amounts due and the payments applied to a bill. The lock action ends the current local session and requests server sign-out.

### Files and verification

- Django changes are in `restaurant/models.py`, `access.py`, `serializers.py`, `cashier/{billing,history,services,serializers,urls,views}.py`, `restaurant_admin/{queries,seating,serializers}.py`, migration 0016 and `tests/test_operations.py`. The sales report column alias changed to avoid a conflict with the new tender relation.
- React changes are in the cashier workspace. App, register and transactions handle the shell, event polling, state and lookup. Operations, Workspace, CollectionForm, History and Receipt implement the screens. The Vite build generates the service worker from sw-template.js. The manifest and two icons are in public. Shared sign-in and request handling support immediate lock and HTTP status errors. The restaurant admin cashier and payment settings editors expose only related POS controls.
- With the local database backed up, applied migration 0016 and verified row counts, allocations, foreign keys, QR identifiers and database integrity. No production migration or deployment.
- Django checks, migration drift check, Swagger validation and 65 tests on isolated file-backed SQLite. 63 passed, including the simultaneous payment and request tests. Two PostgreSQL-only tests were skipped. Run those against an isolated PostgreSQL test database before production use.
- All 29 frontend tests, cashier JavaScript type checking and ESLint passed. All four Vite production builds passed.
- Headless Chrome exercised the built cashier with intercepted test responses, isolated from the live API. The dashboard, table selection, keypad, change calculation, external reference forms and receipt PDF rendered at 1366 × 768, 1920 × 1080, 1024 × 768, 768 × 1024 and 390 × 844. Interrupted payment and offline recovery were tested without a second submission. Chrome reported no installability errors on loopback. The worker activated with 11 static entries and no API cache. OS installation and physical printing were not performed.

### Installation and next work

With Django available, run `npm.cmd run build --workspace cashier` and `npm.cmd run preview --workspace cashier` from the frontend root. Open the printed loopback URL on the computer. For a phone or separate tablet use a trusted HTTPS origin with the Django proxy. Use **Device settings → Install cashier app** or the browser install action. The cashier README covers operation and updates.

The next phase can reuse the bill and tender model, role checks, event stream and collection reconciliation. Manual order creation, refunds, approval workflows, shift accounting and expanded history remain Phase 2. There are no existing customer bill requests, tax rules, discounts, service requests or shift records to display. Current totals are daily cashier collections. Gateway verification, hardware and desktop packaging are absent. No kitchen module was added.
