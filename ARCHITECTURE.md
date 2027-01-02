# Restaurant application architecture

## Frontend and backend folders

The frontend workspace is `C:\Users\muham\OneDrive\Desktop\Restaurat_Frontend`. Each role has its own React entry point, routing, screens, build, and development command.

| Role | React folder | Development port | Django folder | Responsibilities |
| --- | --- | --- | --- | --- |
| Main admin | `main-admin/` | 5176 | `restaurant/main_admin/` | Provision restaurants, manage owner access and ordering settings |
| Restaurant admin | `restaurant-admin/` | 5174 | `restaurant/restaurant_admin/` | Manage the restaurant's products, cashiers, tables, QR codes, settings, and sales |
| Cashier | `cashier/` | 5175 | `restaurant/cashier/` | Review open and paid bills, accept and serve rounds, record payments |
| Customer | `customer/` | 5173 | `restaurant/customer/` | Scan a table QR, choose a seat, browse the venue's available products and order at that seat |

Django runs from `C:\Users\muham\OneDrive\Desktop\Restaurat_project` on port 8000. `restaurant/identity/` issues restaurant staff sessions. Role endpoints and business operations live in their respective folders. The roles share domain models, migrations, reusable serializers, and the database lock and event stream used by order transactions. The frontend's `shared/` folder provides role-neutral Vite configuration and staff interface utilities.

```mermaid
flowchart TD
    P["Main admin React"] --> PA["Django main_admin"]
    A["Restaurant admin React"] --> RA["Django restaurant_admin"]
    C["Cashier React"] --> CA["Django cashier"]
    U["Customer React"] --> CU["Django customer"]
    PA --> DB[("Restaurant database")]
    RA --> DB
    CA --> O["Transactional order operations"]
    CU --> O
    O --> DB
```

## Account and order workflow

1. The main admin signs in with a Django superuser account. The platform API checks the superuser role before reading or changing cross-restaurant data.
2. The main admin creates the restaurant and its single owner in one transaction. The owner signs in with the email and password provided. The restaurant admin can create cashier accounts for their own restaurant.
3. The customer scans the shared table QR and picks their seat. The customer API verifies the seat and applies the restaurant's location setting before returning products or accepting an order. Restaurant admins can change **Require customer location** in **Settings → Edit settings**. A visit ID identifies the customer bill, and a request ID makes a retried order round safe.
4. The cashier queue refreshes every five seconds. The cashier processes each round through service, then records the exact payment on the bill. Every request is scoped to the cashier's restaurant.

The customer app requires a Django-generated table code. Its home page opens the QR scanner. For local development, Django defaults to the customer app at `http://127.0.0.1:5173` on loopback requests. For phones, set `MENU_BASE_URL` to the phone-accessible HTTPS customer origin before downloading the QR images. Download the images again after an address change. **Replace QR** invalidates an existing code and is unnecessary for address changes. Each production frontend host forwards `/api/` to the Django server.

## Customer menu appearance

Each restaurant starts with the default menu design and an empty catalog. A new restaurant shows only its own published dishes after the admin adds them. The editor reads `restaurant.default_appearance` from `GET /api/me/`. **Restore default** previews that design, including clearing the custom logo and heading. **Save changes** applies it only to this restaurant and keeps its name, catalog, QR codes and bills.

Open **Menu management → Menu appearance** in the restaurant admin app. On a phone use **More → Menu appearance**. The preview shows up to three available catalog products. The restaurant name is shared across the service. The optional heading replaces “Menu” on the customer page only.

The admin reads the restaurant from `GET /api/me/`. It uploads a new logo with `POST /api/images/`, then sends the changed name and appearance fields to `PATCH /api/restaurant/`. The owner can change `appearance.title`, `logo`, `theme`, `accent`, `font` and `layout`. The logo must be an image from the same restaurant. Clearing it with `null` removes the reference without deleting a possibly shared catalog image. Logos use the menu image service, which stores JPEGs and flattens transparency against white. Use a blank accent to inherit the palette colour.

After a seat is verified, a restaurant without location checks loads its menu automatically through read-only `GET /api/menu/{code}/products/`. Restaurants requiring location use the existing consent button and coordinate submission. Both paths check opening hours and product visibility. Only an explicit order submission writes a bill.

The table QR and selected seat both load the current appearance from `GET /api/menu/{code}/`. A customer can reopen the menu or select **Refresh menu** after changes. The scanner stays generic until Django identifies the restaurant. The installed app icon remains shared.

## Database files

Django uses `db.sqlite3` in the backend root for local development. Store SQLite snapshots under `var/backups/sqlite/` so the root contains only the active database. Git ignores both the active database and the snapshots. Django migrations live in `restaurant/migrations/`.

## Local startup

Run Django from `Restaurat_project`:

```powershell
.\.venv\Scripts\python.exe manage.py migrate
$env:MENU_BASE_URL = 'http://127.0.0.1:5173'
$env:DJANGO_DEBUG = '1'
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Run `npm.cmd ci` once from `Restaurat_Frontend`. In separate terminals in that directory, run `npm.cmd run dev:main-admin`, `npm.cmd run dev:restaurant-admin`, `npm.cmd run dev:cashier`, and `npm.cmd run dev:customer`. Run `npm.cmd run build` to generate a separate `dist/` in each app.

The main admin uses the existing Django superuser. On a fresh database, create it with `manage.py createsuperuser`.

## Table layout and deletion

Every table has one unique QR. Use **Tables & QR codes → View QR** for one table or **Print QR codes / Save PDF** for all filtered tables. The QR identifies the table. A selected seat identifies the guest's ordering location. Existing seat links still resolve for ongoing visits. Replacing the table QR invalidates the previous table and seat links together. Open bills, including transferred ones, prevent replacement.

Restaurant admins manage floors and areas through `/api/areas/` with `kind` set to `floor` or `area`. Each table can have one independent `floor_id` and one `area_id`. Removing a location clears its assignment without changing the QR. Migration 0015 imports each restaurant's former floor and section labels.

Use DELETE on the detail routes for areas, categories, tables, products or variants. Only the restaurant owner has access. Move all products, including archived products, before deleting a category. Separate joined tables and close affected bills first. Removed tables, products and variants stay in the database for historical receipts and disappear from current and archived lists. The product editor saves explicit variant removals with the product version and remaining variants in a single transaction.
