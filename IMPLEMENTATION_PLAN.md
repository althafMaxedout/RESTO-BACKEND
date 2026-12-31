# Restaurant operations implementation plan

## Audit

The Django project is a modular monolith. The restaurant app owns shared models,
token authentication, permissions and the transaction lock per restaurant.
main_admin onboards restaurants using superuser credentials. identity signs in
restaurant admins and cashiers. restaurant_admin manages the menu, staff,
settings, tables, QR images and reports. cashier manages tickets and payment.
customer resolves a seat UUID, checks the ordering area and uses a private visit
identifier to retrieve a bill or append a uniquely identified round. A conditional
unique constraint permits one open bill per seat. Lines snapshot names and prices.
The four sibling React/Vite workspace apps use the existing /api proxy. Staff process order rounds in Orders and Cashier. There is no separate
preparation display or station workflow.
Development uses SQLite and production supports PostgreSQL. Keep both supported.

## Gaps and dependency order

- [x] Inspect repositories, settings, models, API ownership, existing tests and frontends.
- [x] Catalog schema and scoped CRUD. Normalize legacy category strings before
  switching editors. Keep the text API compatible. Add validated pictures, schedules,
  availability, stock, product variants and reusable modifier groups.
- [x] Customer configuration and pricing. Validate choices, lock inventory, snapshot
  prices, restore tracked stock on cancellation and preserve retry semantics.
- [x] Orders. Filter bills and manage each round from acceptance through service,
  with cancellation reasons and live status in staff UIs.
- [x] Tables. Extend the existing seat model with operational details, QR tools
  and safe moves. Keep occupied seats and private visits protected.
- [x] Payments. Add a ledger with unique operation IDs, backfill existing payments,
  preserve legacy settlement and add partial, split and combined collection.
- [x] Settings. Preserve location checks. Apply restaurant-local schedules,
  separate new and repeat ordering, and expose only supported controls.
- [x] Reports and dashboard. Reconcile collections with the ledger independently
  of orders, rounds and line sales. Add date filters, breakdowns and exports.
- [x] Responsive navigation, live refresh, accessible edits and integration QA.

## Implementation log

The schema and API are in place for catalog editing, media, stock, options,
private orders, whole-round updates, transfers, collections and analytics. Customer
configuration and cashier collection screens are wired. Admin pages now cover all these modules. Local SQLite was backed up first.
The migration to 0013 was rehearsed on a private copy. The backup immediately
before that migration was before-0013-95dcc5d525.sqlite3. All existing bill,
order, account, QR, table, product and payment records were compared afterward.
The first two migrations were rehearsed in memory and checked against old prices,
settings, QR codes, bill identities, and round request IDs. Table groups in 0012
allow reversible joint service while preserving seat-level visits. No application
server started and no production operations performed.

## Verification and safety

- [x] Check migrations on isolated test databases including migration from legacy data.
- [x] Run Django regression tests, authentication and cross-restaurant negatives.
- [x] Check catalog validation, guest privacy, pricing, retries, round transitions, transfers,
  reconciliation, settings and invalid operations. Exercise PostgreSQL races when available.
- [x] Run frontend tests, workspace builds and browser checks where available.
- [x] Check schema, document changed files, endpoints, limits and outstanding work.

### Verification results

- Django ran 44 tests in an isolated, file-backed SQLite test database.
  42 passed including the concurrent duplicate order and simultaneous
  payment checks. Two existing PostgreSQL-only row-lock tests were skipped.
  Use `.\.venv\Scripts\python.exe manage.py test restaurant` for a normal run.
  The default in-memory SQLite test runner also skips the two file-backed
  concurrency tests. Use a disposable PostgreSQL test environment before launch.
- Django system checks, migration drift and pending-migration checks, Swagger
  schema validation with fail-on-warn, and git diff whitespace checks passed.
- In Restaurat_Frontend, `npm.cmd test` passed all nine tests and
  `npm.cmd run build` built all four apps. No independent lint or TypeScript
  scripts are configured in these workspaces.
- Headless Chrome tested all nine admin views at 320, 390, 768, 960 and 1366 CSS
  pixels. The tests loaded production bundles and routed API calls to Django
  test-client responses. A separate test used an in-memory SQLite copy and
  authenticated test clients to create a variant, order it, serve it, collect
  an equal share, and settle the remainder across two tenders. No test data
  was added to the working database. Real phone installation, live networking,
  external payment processing and physical printing remain unverified.

Before rollout back up the database and media, test restore, pause writes, inspect
the migration plan and rehearse on a copy. Apply migrations before switching all
clients together. Verify old QR codes, category associations and paid totals.
No data resets or production operations. After new payments or multiple variants
on one order, reversing migrations may lose records or violate old constraints.
Roll back by pausing traffic, preserving a copy of new writes, restoring the
pre-upgrade backup and matching application versions, then reconciling any new
transactions before resuming. Never replay collections automatically.

## Operating the local installation

Use the existing virtual environment in Restaurat_project. For a **local development**
database after making a verified backup, check and apply migrations. The local
workspace already has migrations 0010 through 0013. On this machine the ignored
pre-upgrade backup is `before-operations-04021cdeeb.sqlite3`. Treat it as private.

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py migrate --plan
.\.venv\Scripts\python.exe manage.py migrate
$env:MENU_BASE_URL = "http://127.0.0.1:5173"
$env:DJANGO_DEBUG = "1"
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

The optional debug flag makes local Swagger available at
`http://127.0.0.1:8000/swagger/`. Leave debugging off in production.
For a real phone set MENU_BASE_URL to the phone-reachable origin of the customer
app before generating the images. A loopback URL points to the phone itself.
Use HTTPS with the API proxy for camera, location and home-screen installation.
Changing the menu origin requires printing the updated links. Seat UUIDs can stay
unchanged. No server process is started by either project when running tests.

From the sibling Restaurat_Frontend folder, run each needed command once in
its own terminal. An existing running app can be refreshed in the browser.

| App | Command | Development port |
| --- | --- | --- |
| Platform | `npm.cmd run dev:main-admin` | 5176 |
| Restaurant | `npm.cmd run dev:restaurant-admin` | 5174 |
| Cashier | `npm.cmd run dev:cashier` | 5175 |
| Customer | `npm.cmd run dev:customer` | 5173 |

1. Sign in to Restaurant admin with the existing owner account. Open Settings.
   Check the time zone, ordering controls and accepted payment methods.
   With automatic hours enabled, each period is a service window. Use multiple
   periods for breaks. Equal start and end means a full day. Holidays override hours.
2. Create a category and a product. A category can also be created from the product
   editor. Enter a lower display order to move a product or category up the menu.
   A blank variant quantity means unlimited. Stock is reserved when the round is
   submitted. Cancelling before service restores tracked stock. Disable obsolete
   options to preserve historical references. Archive products to remove them from sale.
3. Open Tables & QR codes. Choose a seat for a private order. Optionally enable
   a shared table QR to show the seat picker. Print or save PDF using the browser.
   Replacing a QR invalidates the old code. Joining tables keeps their individual
   seat codes and bills. After a transfer the existing guest keeps their original
   tab and private visit. The assigned seat and bill move together.
4. Open Orders or Cashier. Accept, prepare, mark ready and serve each round.
   Orders includes history, transfer, rejection and cancellation. Live orders
   and tables refresh every 5 seconds, overview every 15 seconds.
   The public menu includes a manual stock refresh.
5. Collect from Cashier once rounds have been served or cancelled. For an equal
   split, enter the number of remaining people before each payment. The first
   share rounds up to the next paise. A combined payment distributes tenders in
   the submitted bill order. Item-level allocation is disabled after an unassigned
   partial amount. Only record payments actually received. The app does not
   capture online funds or verify a payment processor.
6. Compare the Sales & reports page with payment history. Collections use payment
   timestamps. Gross and average completed bills use closure timestamps. Orders
   opened use opening timestamps. Dashboard occupancy and balances remain live.
   Tender and cashier filters affect the payment ledger. Product and category
   filters affect completed item sales. Export CSV or use Print / Save PDF.

## API and data changes

All paths below are relative to `/api/`. Existing staff token authentication,
cashier access to basic products and orders, and owner-only administration remain.
The restaurant comes from the authenticated role or QR. Never submit a tenant ID.

| Path | Usage |
| --- | --- |
| `categories/`, `addon-groups/` | Owner list, create, retrieve and PATCH by ID |
| `products/` | Category, stock, scheduling, variant and group references. Supports search, state, category_id, food_type, sort and page |
| `images/`, `images/{uuid}/` | Owner multipart POST file, then public read of re-encoded menu JPEG by UUID |
| `menu/{code}/` | Resolve table picker or seat. POST optional coordinates and X-Visit-ID for the menu |
| `menu/{code}/order/` | Submit product_id, quantity, optional variant_id and addons with id and quantity. Retry with the same private visit and request_id |
| `orders/`, `orders/{id}/rounds/{round}/` | Filter by status, payment, stage, search, payable and page. PATCH the round status with optional reason or rejected |
| `orders/{id}/transfer/` | Owner POST destination seat_id |
| `tables/`, `tables/{id}/qr/` | PATCH grouping or table settings. GET one QR PNG per table and POST to rotate it |
| `areas/`, `areas/{id}/` | List, create, rename or delete a floor or area |
| `tables/{id}/`, `products/{id}/`, `categories/{id}/`, `variants/{id}/` | Owner-only DELETE with bill and history protection |
| `collections/` | Staff POST request_id, bills and payments. Each bill includes order_id, outstanding, amount and optional items. Each tender includes method and amount. Retry only an identical request with the same UUID |
| `reports/analytics/` | Owner local date period or custom start/end up to 366 days, method, cashier, product and category |
| `restaurant/`, `me/` | Owner PATCH settings and staff GET profile |

Migrations in restaurant/migrations are 0010_operations (schema),
0011_preserve_catalog_and_bills (legacy categories, stock visibility, QR and
payment backfill) and 0012_table_groups (joined tables and mixed tender display).
0013_retire_display_and_configure_currency stores currency per restaurant,
leaves obsolete preparation fields read-only for historical preservation and
makes newly created products unspecified until the owner selects a food type.
The backfill has no destructive reverse operation. Use the backup rollout procedure
above. Old item categories reflect the product category at migration because the
old schema kept no category history. Order prices and seat codes remain intact.

## File inventory

- Django additions under restaurant include scheduling.py, cashier/billing.py,
  customer/pricing.py, restaurant_admin/catalog.py, analytics.py and seating.py,
  the four migrations, tests/test_operations.py and tests/test_payment_race.py.
- Django changes include shared models.py, serializers.py and queries.py,
  main_admin/serializers.py, cashier serializers/services/urls/views, customer
  serializers/services/views and restaurant_admin queries/serializers/urls/views.
- Restaurant admin React additions under src include Catalog.jsx, Operations.jsx,
  TableTools.jsx, Reports.jsx, Settings.jsx and operations.css. Updated App,
  Navigation, Overview, api, dialogs, editors, main and pages. Retained the
  existing dashboard styles and app manifest.
- Customer adds Choices.jsx and updates LiveMenu, live-order, feedback, seat,
  main and live.css. Cashier adds CollectionForm.jsx, collection.css, money.js
  and test/money.test.js and updates App and package.json. Shared Currency.jsx, request-id.js
  and the root test script serve the React workspace.

## Operational limits

- The order workflow operates on whole rounds. The service rejects obsolete
  item-level status updates. No station controls, preparation tickets, or
  readiness timers are exposed to staff.
  Waiter assignment is a text label pending staff roles. Joining tables groups
  service and collection. It does not rewrite historical bills.
- Existing currency and dine-in service are retained. New restaurants use
  RESTAURANT_CURRENCY from Django settings. Use a currency with two decimal places.
  The value is stored on creation. There is no automatic currency conversion. No invented customer counts,
  tax, discounts, refunds or profit. Advanced settings, automated alerts,
  map picker, branding, separate staff permissions and provider integrations
  remain outside the implemented core.
- Menu pictures are stored as validated JPEGs in the database. Plan storage
  limits and unused upload cleanup before high-volume rollout. Menu image URLs
  are public. Use only public menu artwork.
- The dashboard uses bounded date ranges and polling. Paginated orders, product
  filters and cashier history use the API. Table selection and menu
  choice lists follow pagination to build a complete local view. Load-test
  large installations before launch. Product totals group by snapshot label.

## Data policy for local development

User-created records live in the database even when a user chose a generic name.
No example restaurants, users, orders, payments or products are inserted at startup.
Only tests use isolated fixtures. The admin and cashier UIs obtain currency and
enabled payment methods from the restaurant profile. The menu obtains restaurant
identity, currency, table, seat and available products from the QR endpoints.
An empty restaurant has no sales or orders. The application does not generate
replacement values when the API is unavailable.

## Later phases

Phase 2 adds permission grants and staff roles before shifts, refund and discount
workflows, service requests, expanded feedback, audit trails, advanced reporting
and receipt printing. Retain the existing cashier login and guest feedback.
Phase 3 planning only. Model branches under restaurant ownership, stock movements
per branch linked to ingredients, recipes, suppliers and purchases. Reconcile cost
and expense ledgers before profit reporting. Keep reservation intervals, opt-in
loyalty and delivery fulfillment separate from private dine-in visits.
