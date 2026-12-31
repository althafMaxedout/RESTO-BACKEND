# Restaurant backend system design

The service runs as one Django application. PostgreSQL owns durable order state, payment records and the cashier notification stream. SQLite supports local development. Keeping these records together lets a single transaction commit a bill and its notification together.

## Components and ownership

```mermaid
flowchart TD
    G[Customer React] -->|Seat code and visit ID| H[Same-origin API requests]
    F[Cashier React] -->|Staff token| H
    A[Restaurant admin React] -->|Owner token| H
    P[Main admin React] -->|Platform token| H
    H --> V[Django permissions and serializers]
    V -->|Validated orders| S[Order services]
    V -->|Restaurant provisioning| M[Platform services]
    M --> D
    V -->|Scoped reads| Q[Queries]
    S -->|Atomic writes| D[(PostgreSQL)]
    S --> Q
    Q -->|Scoped reads| D
    D -->|Order event pages| Q
```

The customer app uses the Django API to verify table QR codes and selected seats, load products, and send orders. Browser tab storage holds the cart draft and visit identifier. [Application folders and role architecture](ARCHITECTURE.md)

### Security boundaries

All four apps use `shared/api-fetch.js` for API requests. The browser sends explicit tokens or guest visit IDs to same-origin API paths. Redirects are rejected and requests omit cookies and referrers. Django checks permissions and restaurant ownership on the server. Only the platform role can provision restaurants.

The development proxy validates its upstream address before it forwards credentials. The production frontend host must route `/api/` to Django over a trusted connection. Only variables with the `VITE_PUBLIC_` prefix are intended for browser code. Store database credentials and signing keys exclusively on the backend.

Django marks private API responses, including errors and QR downloads, as private and non-cacheable. Public catalog JPEGs retain their existing cache policy. Catalog queries restrict products, categories and add-on groups to the current restaurant. Checkout rebuilds its indexes inside the order transaction and discards them afterward.

| Module | Responsibility |
| --- | --- |
| `access.py` | Authenticate staff and enforce the cashier and restaurant-admin roles |
| `views.py`, `serializers.py` | Translate requests, validate fields and return the API representation |
| `services.py` | Enforce seat ownership, request retries, valid state transitions and payment rules |
| `queries.py` | Load receipts, active seats, event pages and daily totals |
| `models.py`, `migrations/` | Enforce persistent relationships, uniqueness and indexes |

## Order lifecycle

1. The table QR returns the available seat numbers and identifiers for that table. The customer selects a seat and the server verifies it against the restaurant. It checks coordinates when listing products and submitting items. The phone supplies these coordinates, so they cannot prove physical presence.
2. The order service maps each product ID to its requested quantity. The database supplies available products and prices in bulk. The service snapshots prices and names on the line items.
3. The open bill belongs to a seat and visit. A conditional unique constraint prevents a second open bill at that seat. An existing visit can add a new round. A repeated request ID with the same quantities and note returns the current bill without adding another round. A changed payload for that request ID conflicts.
4. The cashier processes each round independently. The transition map permits submitted → accepted → preparing → ready → served. Cancellation is possible before service. A fully cancelled order frees the seat.
5. Settlement validates the pending rounds and total against one prefetched bill. Recording a payment closes the order and releases the seat. Repeating the same payment returns the receipt. Payment processing happens outside this service.

## Concurrency and recovery

On PostgreSQL the order service locks the restaurant row before changing bills or publishing events. This serializes changes within one restaurant. Other restaurants can continue independently. A failed event insert rolls back its order change. A unique constraint on the order and request ID provides a second guard against duplicate rounds.

Keep the lock until commit. A sequence number alone does not guarantee commit order. Without coordination a cashier could advance a cursor past a lower ID that is still uncommitted. Before narrowing the lock to a seat, design a separate ordered publication step and test delayed commits. Track lock waits per restaurant before increasing complexity.

The cashier saves `next_after` only after processing a page, deduplicates by event ID and immediately fetches the next page when `has_more` is true. On reconnect it can replay events or refresh open orders and table occupancy. Events are read via polling. The restaurant key on each event comes from its order's seat. Reads also check the owning restaurant through the order relationship.

## Data structures and costs

| Operation | Implementation and cost |
| --- | --- |
| Look up cart items | React builds a product map per menu refresh and a variant map per product. Building these indexes costs O(products + variants) time and space. Each ID lookup takes expected O(1) time. |
| Identify a selection | Django keys a dictionary by product ID, variant ID and sorted add-on ID/quantity pairs. Different choices for one product remain separate. Repeated identical selections are rejected. A round accepts up to 100 lines. |
| Price customizations | Index each requested product's variants and enabled add-ons once. A line with g groups and a selected add-ons takes O(g + a log a) time to check limits and preserve display order. A counter enforces the total quantity per product across all lines. |
| Validate a round transition | Dictionary of permitted next states with set membership. Constant work per transition. |
| Validate and return a receipt | Prefetch rounds and lines in batches. O(r + i) work and memory for r rounds and i items. Read query count stays fixed for a single receipt. |
| Display table occupancy | Filter the left join to open orders so empty seats remain visible. Count only submitted rounds for that bill. |
| Poll notifications | A composite index on restaurant and event ID supports seeking after a cursor. Read at most 101 events to return 100 with a continuation flag. |
| Sum daily sales | Filter paid bills using a timestamp range from local midnight inclusive to next midnight exclusive. A partial index covers paid closing times. Group by payment method in SQL. |

## Measured checkout cost

An isolated SQLite run used an authenticated API test client with one product per served round. The counts below include transaction statements and receipt serialization. They exclude token lookup, fixture preparation and network time.

| Served rounds | Previous SQL statements | Current SQL statements | Current SELECTs |
| ---: | ---: | ---: | ---: |
| 1 | 12 | 8 | 4 |
| 20 | 31 | 8 | 4 |

The four reads load the locked restaurant, the bill with its seat and table, the rounds, and the items. Larger bills still take more work to total and serialize. These measurements describe database calls. They do not predict response time under concurrent traffic.

## Database upgrades

Apply the migrations as one release while the old event writers are stopped. The first migration assigns each historical event its order's restaurant in the database. The next enforces a required key and creates the two indexes. Existing event IDs stay valid for cashier cursors. For a large live database, measure migration lock time on a copy before scheduling the upgrade.

## Verification and future changes

Run `manage.py test restaurant.tests` on both databases. The PostgreSQL suite covers races that SQLite cannot reproduce. The query tests check small and large bills, event pagination with interleaved tenants, rollback on notification failure, seat occupancy and local midnight boundaries.

When extending a workflow, document who owns the data, define its valid states and retry behaviour, and test authorization and failure paths. For a busy read path, measure query counts with realistic sizes and inspect the plan before adding an index or a cache. Measure response times, lock waits and notification lag under actual traffic before choosing a different architecture.
