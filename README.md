# Dynamic Tiffin Centre

**A customisable, affordable Indian meal ordering platform.**
*Your Food. Your Choice. Your Budget.*

Dynamic Tiffin Centre is a working prototype of an ordering system for a homestyle tiffin kitchen in Gurugram. Customers build their own tiffin item by item, set a budget, subscribe to daily meals, and choose takeaway or delivery. A kitchen screen and an admin back office run the operation.

> **Prototype status:** every feature listed below works end to end against a real database. Online payments are **simulated**: no payment gateway is connected and no money moves. Delivery tracking is **status-based** (no GPS). See [Known limitations](#known-limitations).

---

## Contents
1. [Quick start](#quick-start)
2. [Demo accounts](#demo-accounts-local-development-only)
3. [Walkthrough: customer → kitchen → admin](#walkthrough-customer--kitchen--admin)
4. [Features](#features)
5. [Tech stack](#tech-stack)
6. [Project structure](#project-structure)
7. [Configuration](#configuration-env)
8. [Database, sample data and migrations](#database-sample-data-and-migrations)
9. [How the business logic works](#how-the-business-logic-works)
10. [Security](#security)
11. [Payment gateway integration](#payment-gateway-integration)
12. [REST API](#rest-api)
13. [Running the tests](#running-the-tests)
14. [Deploying to production](#deploying-to-production)
15. [Known limitations](#known-limitations)

---

## Quick start

Requirements: **Python 3.10+** (tested on 3.13, Windows 11).

```bash
# 1. (optional) create a virtual environment
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux

# 2. install dependencies
pip install -r requirements.txt

# 3. run
python app.py
```

Open **http://127.0.0.1:5050**.

On first run the app:
* creates `.env` from `.env.example` with a random `SECRET_KEY`;
* creates the SQLite database at `instance/tiffin.db`;
* loads the sample data (menu, packages, specials, plans, customers, ~90 days of orders, inventory, expenses).

To wipe everything and reload fresh sample data at any time:

```bash
python seed.py
```

> Port 5050 is the default because port 5000 is often taken (on macOS by AirPlay, and often by other local projects). Change it with `PORT=` in `.env`.

---

## Demo accounts (local development only)

| Role     | Email                   | Password       | Lands on |
|----------|-------------------------|----------------|----------|
| Admin    | `admin@tiffin.local`    | `Admin@123`    | `/admin` |
| Kitchen  | `kitchen@tiffin.local`  | `Kitchen@123`  | `/kitchen` |
| Customer | `customer@tiffin.local` | `Customer@123` | `/build-tiffin` |

Eight more sample customers (`*@example.com`, password `Sample@123`) own the historical orders.

These accounts exist **only for local development**. The login page shows them only when `APP_ENV` is not `production`, and in production **demo accounts are refused at login** even if they are still in the database. Do not seed a production database with `seed.py`.

---

## Walkthrough: customer → kitchen → admin

Use three browser windows (or one normal and two private windows) so each role has its own session.

1. **Customer**: log in as `customer@tiffin.local`.
   * **Build Your Tiffin**: tap ₹70 in the budget bar and pick a suggested tiffin, or add items yourself. Change a dal to *Large*, add a cooking note, pick *Takeaway* and a time slot, then **Add tiffin to cart**.
   * **Cart**: change quantities and apply coupon `TIFFIN10` (10% off, up to ₹40, on orders above ₹100).
   * **Checkout**: choose *Cash on delivery*, then **Place order**. You land on the live tracking page.
   * Optional: place another order with *UPI (demo)* to see the clearly labelled payment simulator (success or failure).
2. **Kitchen**: log in as `kitchen@tiffin.local`.
   * The new order appears in the **New** column within 10 seconds. Click **Accept → Start preparing → Mark ready**. Accepting deducts ingredients from inventory.
   * For delivery orders, assign a rider and dispatch on **Dispatch**. Use **Availability** to switch items off when they run out.
3. **Customer**: the tracking page updates by itself as the status changes.
4. **Admin**: log in as `admin@tiffin.local`.
   * **Dashboard**: revenue, order counts and charts, all computed from the database. Your new order is included.
   * **Orders**: open the order and mark it *Delivered* or *Picked up*. COD is recorded as paid at that point.
   * **Inventory**: see the stock deducted for the order and the low-stock alerts.
   * Also try **Finance**, **Costing**, **Reports** (CSV export), **Coupons**, **Subscriptions** and **Delivery zones**.

---

## Features

### Customers
* **Homepage** with today's special, packages, budget shortcuts and popular items.
* **Build Your Own Tiffin**: Roti / Dal / Sabzi / Rice / Extras / Beverages. Per-item quantity and Small / Regular / Large portions, a live summary that is re-priced by the server, delivery or takeaway, cooking notes, day and time slot, and saving the tiffin as a favourite.
* **Budget meal builder**: ₹50 / ₹70 / ₹100 / ₹150 or a custom amount. Suggestions **never exceed the budget**, show the amount left over, and can be customised. If nothing fits, it shows the cheapest complete meal and the items you can afford.
* **Meal packages**: Mini, Regular, Premium and Healthy (admin-editable). Each can be ordered as-is or opened in the builder to customise.
* **Daily specials**: a weekly Mon–Sun schedule plus one-off future dates.
* **Menu**: search, category, veg filter, price range, and sort by popularity, price or name.
* **Personal home page** (signed-in customers): a live strip for an order in progress; **Order again** cards for the customer's repeat orders, re-priced for today with unavailable items flagged; **Picked for you** suggestions; one-tap saved combos; and a "your usual ₹X tiffin" budget shortcut. See *Recommendations* below.
* **Cart**: **Complete your meal** suggestions (a missing dal, sabzi or roti/rice first, then add-ons other customers order with what's in the cart), **save the cart as a named combo**, a hint for the best coupon you qualify for (or how much more unlocks one), the real delivery charge for your default address, and an "add ₹X for free delivery" nudge.
* **Checkout**: the default address, last-used payment method and phone are pre-selected. Closed time slots are disabled (the same rules as the server check) and refresh when the date changes. There's a plain-language "Delivery tomorrow, 1–2 PM" line, a live total on the Place order button and an Edit cart link. COD, UPI (demo), Online (demo) or wallet credits.
* **Reorder**: "Order again" on past orders opens a preview of every line at today's price (up, down or unavailable) before anything is added. You can then add it to your cart, replace your cart, or reorder and go straight to checkout. Fulfilment type and kitchen notes are carried over.
* **Saved combos / favourites**: save from the builder, the cart or a past order; rename, edit in the builder, delete, and reorder in one tap at today's prices.
* **Order tracking**: Placed → Accepted → Preparing → Ready → Out for delivery → Delivered (or Cancelled, with a reason). Updates automatically.
* **Account**: profile, password, addresses, order history, favourites, subscriptions, wallet ledger, offers and feedback.
* **Notifications** for order and subscription events.

### Subscriptions
* Four plans (7-day, 15-day, 30-day, Lunch + Dinner), editable by admin.
* Lunch, dinner or both; start date, address, time slots and a default meal.
* **Calendar** with per-day customisation (change meal or add a note), **skip** a day (the meal moves to the end), **pause / resume**, cancel (pro-rata refund as wallet credits if prepaid), and renew.
* Remaining meals and validity are computed from the actual meal rows. Duplicate meals are impossible (database unique constraint plus idempotent generation).
* Kitchen or admin **generate the day's subscription orders** with one click. Re-running it never duplicates orders.
* No recurring auto-payment. Each subscription is paid once (cash or demo).

### Kitchen (tablet friendly)
* Live board polling every 10 seconds, in three columns: New / In the kitchen / Ready.
* Cards show order number, customer, items with quantity and portion, notes, order time and a **required-by** time.
* One-tap Accept / Start preparing / Mark ready / Send out / Picked up.
* Prep list (total quantities to cook), order counts, item availability toggles, and dispatch with rider assignment.

### Admin
* **Dashboard**: total and today's revenue, order counts by state, customers, active subscriptions, average order value and low stock. Charts: daily, weekly and monthly revenue, orders by status, popular items, customer growth and revenue by category.
* **Food items**: CRUD, image upload, portions and prices, availability dates, prep time, packaging and prep cost, and a recipe (ingredients per Regular portion).
* Categories, packages and daily specials (with images and availability).
* **Orders**: search and filters, details, status changes, cancel with reason, rider assignment and status history.
* **Customers**: list, detail, activate/deactivate and wallet credit.
* **Inventory**: stock, minimum level, purchase price, supplier, purchases, wastage, counted stock, consumption, low-stock alerts and full movement history.
* **Costing & profit**: per-item variable cost and gross margin.
* **Finance**: revenue, gross margin, expenses, operating profit and cash flow for any period.
* **Expenses**: rent, salary, electricity, gas, delivery, marketing, packaging and miscellaneous.
* **Coupons**: percentage or fixed, minimum order, max discount, start and expiry dates, max uses, per-customer limit, new customers only, and orders or subscriptions.
* **Subscriptions**: plans, subscribers, pause / resume / cancel, "cash received", and meal generation.
* **Delivery zones**: pincodes, charge, free-delivery threshold and ETA, plus active deliveries.
* **Feedback**: ratings and replies.
* **Reports** with CSV export: sales, orders, customers, inventory, subscriptions, expenses and stock movements.

---

## Tech stack

| Layer | Choice |
|-------|--------|
| Backend | Python 3, Flask 3, Flask-SQLAlchemy (SQLAlchemy 2), Flask-Login, Flask-WTF (CSRF), Flask-Migrate |
| Database | SQLite (default). PostgreSQL works by changing `DATABASE_URL` |
| Frontend | Jinja2 templates, Bootstrap 5.3, vanilla JS (Fetch API), Chart.js 4, Font Awesome 6 |
| Tests | pytest |

There is no build step and no Node.js. CSS and JS libraries load from public CDNs (jsDelivr / cdnjs / Google Fonts), so the browser needs internet access for styling.

---

## Project structure

```
app.py               App factory, error handlers, security headers, CLI; `python app.py` runs it
config.py            Settings from environment / .env
extensions.py        db, migrate, login_manager, csrf
dbtypes.py           Money (stored as integer paise) and Quantity (integer thousandths) column types
models.py            All database models (26)
utils.py             Validation helpers, IST time, time slots, role_required, safe image upload
seed.py              Sample data (python seed.py resets the DB)
routes/
  auth.py            register / login / logout
  customer.py        storefront, builder, cart, checkout, orders, favourites, subscriptions, profile
  kitchen.py         kitchen board, availability, dispatch
  admin.py           back office
  api.py             JSON endpoints used by the frontend
  payments.py        demo payment simulator
services/
  pricing.py         ALL price, discount, coupon and delivery calculations
  ordering.py        cart, checkout, status workflow, cancellations, refunds, favourites
  budget.py          budget suggestions
  recommend.py       personal picks, "order again", complete-your-meal, reorder preview, coupon hints
  inventory.py       stock movements and recipe-based consumption
  subscriptions.py   meal generation, pause/resume/skip, order generation
  analytics.py       dashboard, finance and reports
  payments.py        payment modes (demo) and where a real gateway plugs in
  menu.py, notifications.py
templates/           Jinja2 templates (customer, auth/, kitchen/, admin/, partials/)
static/              css/style.css, js/*.js, images/ (food illustrations generated by seed.py; uploads/)
tests/               pytest suite
instance/tiffin.db   SQLite database (created at runtime)
```

---

## Configuration (`.env`)

| Variable | Default | Purpose |
|----------|---------|---------|
| `APP_ENV` | `development` | `production` enables secure cookies, hides and refuses demo logins, and requires `SECRET_KEY` |
| `SECRET_KEY` | random (auto-generated into `.env`) | Session signing. **Required in production** |
| `DATABASE_URL` | `sqlite:///instance/tiffin.db` | e.g. `postgresql+psycopg://user:pass@host/db` |
| `SESSION_COOKIE_SECURE` | `0` | Set to `1` behind HTTPS (forced on in production) |
| `PAYMENT_MODE` | `demo` | `demo` = simulated UPI/online payments. Anything else disables them (cash only) |
| `AUTO_SEED` | `1` | Load sample data on first start (development only) |
| `PORT` | `5050` | Port for `python app.py` |

Secrets are never hard-coded. `.env` is listed in `.gitignore`.

---

## Database, sample data and migrations

* Tables are created automatically in development. Explicit commands also exist: `flask --app app init-db` creates tables, and `flask --app app seed` resets and loads sample data.
* **Money** is stored as integer paise and **stock** as integer thousandths, so there are no floating-point rounding errors. Python code always works with `Decimal`.
* **Order items are immutable snapshots**: name, portion, unit price, cost and package contents are copied at order time, so later menu or price changes never alter past orders or reports.
* All sample data is fictional and labelled as such (customers use `@example.com`).
* Food images are **generated SVG illustrations**, not photographs. Upload real photos from *Admin → Food items → Edit* (JPG/PNG/WebP/GIF, up to 2 MB).

**Schema changes with Flask-Migrate** (recommended once you have real data):

```bash
flask --app app db init        # once
flask --app app db migrate -m "describe change"
flask --app app db upgrade
```

**Switching to PostgreSQL:** `pip install "psycopg[binary]"`, set `DATABASE_URL`, then run `flask --app app db upgrade` (or `init-db`). No code changes are needed.

---

## How the business logic works

**Pricing (server-side only).** The browser sends only *what* the customer wants (item id, portion, quantity). `services/pricing.py` looks up current prices, checks availability for the chosen day, applies the portion price, validates the coupon and adds the zone delivery charge. Prices, totals or payment status sent from the browser are ignored. Checkout re-prices everything again before saving.

**Portions.** Each item has its own Small / Regular / Large price, set by the admin. The item's base price *is* the Regular price. Each portion also has a *quantity factor* (default 0.7 / 1.0 / 1.5) used for inventory and cost.

**Budget builder.** Enumerates every roti × dal × sabzi × rice × extra combination available today, keeps only combinations with a carb and a curry whose **total ≤ budget**, then ranks them by budget use and balance. Regular portions come first; if fewer than four Regular meals fit, Small dal/sabzi/rice portions are tried too (so ₹25 gets 2 rotis + a small sabzi instead of "nothing fits"). The budget is the food total; delivery (if any) and coupons are applied at checkout. The cards are re-priced by the server.

**Delivery.** Pincode → zone → charge, with free delivery above the zone's threshold (applied after discount). Pincodes outside every zone can't order delivery (takeaway still works).

**Order workflow.** `placed → accepted → preparing → ready → out_for_delivery → delivered`. Takeaway skips out-for-delivery. Kitchen staff can move orders forward but cannot cancel. Customers can cancel only while an order is still *placed*. Admins can cancel any open order, and a reason is required. Unpaid demo orders cannot be accepted.

**Inventory consumption (clearly defined).** Each food item has a recipe giving the ingredient quantities for **one Regular portion**. When an order is **accepted**:

```
ingredient used = recipe quantity × portion quantity factor × quantity ordered
```

Package items use their component items' recipes. Every deduction is written as a `consumption` stock movement linked to the order. If an accepted order is cancelled, exactly what those movements deducted is returned (`return` movement, same unit cost), even if the recipe was edited in between; "stock consumed" in the finance view is net of these returns. Stock may go negative, which flags a shortage rather than blocking the kitchen. Daily specials have no recipe; their cost is an admin-entered estimate per plate.

**Costing & profit (definitions used everywhere).**
* *Variable cost per unit* = ingredient cost (recipe × latest purchase price) + packaging cost + prep cost (labour/gas estimate). Snapshotted on each order item.
* *Revenue* = totals of non-cancelled orders that are paid or payable (COD), plus **subscription revenue earned**. Demo payments are counted in revenue but reported separately.
* *Subscription revenue earned*: a plan's price is spread evenly over its meals and recognised as each meal is sent to the kitchen (the day its food cost is booked). The rest is *unearned revenue* - prepaid meals still owed - shown separately on the dashboard and finance page. Booking the whole plan price on the sale date would overstate the period's margin, because the matching food cost only arrives as meals are cooked.
* *Gross margin* = revenue − variable cost of goods sold.
* *Operating profit* = gross margin − operating expenses (rent, salary, etc.).
* *Cash flow* = cash actually collected (COD/cash) − (expenses + stock purchases). Demo and wallet payments are **not** cash.

**Subscriptions.** Creating a subscription writes one meal row per day per meal type. Skipping marks a meal *skipped* and appends a replacement after the last meal. Pausing marks every meal from today on that hasn't gone to the kitchen as *paused*. Resuming restores the ones dated today or later; the ones whose date passed are marked *skipped* and replaced at the end. Remaining meals = scheduled meals from today onward (plus paused ones while paused). Daily order generation turns *scheduled* meals into zero-value kitchen orders, and the meal is linked to its order, so running it twice creates nothing new. Other rules:
* If staff cancel a subscription meal's order, a replacement meal is added at the end.
* Subscribers can choose any active package priced **up to the plan's default package**. Without this cap, a ₹2,099 / 30-meal plan (₹69.97 a meal) could be filled with ₹119 Premium Meals that cost ₹89 to make. Admins must set a default package on each plan, and get a warning if the per-meal price is below its food cost.
* Cancelling refunds, as wallet credits, the value of exactly the meals being cancelled (`price − price × meals kept ÷ total meals`). A cash plan that was never collected stays payable for the meals already served.
* A subscription can be renewed only once.

**Recommendations (`services/recommend.py`).** Every suggestion comes from real data and is priced by the server. Adding one goes through the normal validated cart API.
* *Customer profile*: the last 40 non-cancelled, non-subscription orders. Each item is weighted by recency (an order 30 days old counts half), package components count too, and the usual portion per item is remembered. A customer who has only ever ordered veg is never shown non-veg dishes.
* *Picked for you*: your regulars ("Your regular · 6×"), then items other customers order **together with** your regulars (co-occurrence over the last 400 orders), today's special, then the most-ordered dishes. At most two per category, and only items orderable today. New customers see the most-ordered dishes, labelled as such.
* *Order again*: past orders grouped by identical contents, ranked by how often they were repeated.
* *Complete your meal*: fills a missing dal, sabzi or roti/rice first (choosing your favourite, then what's ordered together, then popularity), then add-ons ordered together with the cart.
* *Coupon hint*: every active coupon is checked with the same `validate_coupon` used at checkout. The best saving is offered, or the smallest top-up that would unlock one. Nothing is applied automatically.

**Admin price checks.** Portion prices must rise with size (Small ≤ Regular ≤ Large), and quantity factors must be below 1 for Small and above 1 for Large. Saving an item or package priced below its variable cost, or a package dearer than its items bought separately, shows a warning.

---

## Security

* Passwords hashed with Werkzeug (PBKDF2/scrypt). Registration enforces at least 8 characters with a letter and a number.
* Login clears the old session first (prevents session fixation), and Flask-Login session protection is set to `strong`.
* **Role-based authorisation** on every route (`role_required`). Admin routes are guarded at blueprint level. Kitchen staff cannot reach admin pages or cancel orders. New registrations are always customers.
* **CSRF protection** on every form and on JSON requests (`X-CSRFToken` header).
* **Ownership checks**: customers can only see and act on their own orders, addresses, subscriptions, favourites and payments. Other people's records return 404.
* **Server-side pricing and coupon validation.** Customers can never set a payment status. It changes only through the payment service (demo simulation), a staff action ("cash received", delivered COD), or refunds.
* Input validation on all forms (lengths, Indian phone numbers, pincodes, dates, quantities 1–50, money ranges). SQL injection is prevented by the ORM's parameterised queries.
* **Safe uploads**: extension allow-list, image magic-byte check, random file names and a 2 MB limit.
* Secure session cookies (HttpOnly, SameSite=Lax, Secure in production), plus `X-Content-Type-Options`, `X-Frame-Options` and `Referrer-Policy` headers.
* CSV exports neutralise spreadsheet formula injection.
* Secrets come from the environment. No API keys or credentials are included.

---

## Payment gateway integration

The app **does not process real payments**. With `PAYMENT_MODE=demo`:
* *UPI (demo)* and *Online (demo)* open a page clearly marked **"Simulated payment – no money will be charged"**, where you choose Success or Failure.
* The result is stored as `demo_paid` (never `paid`) with `is_demo = true`, and is labelled "Demo payment" everywhere.
* Cash on delivery is recorded as paid only when staff mark the order delivered or picked up.

To connect a real gateway such as Razorpay:
1. Implement `RazorpayProvider` in `services/payments.py`: create the gateway order and verify the signature.
2. Add a **webhook** route that verifies the signature server-side and only then sets `payment.status = "paid"` (and `order.payment_status`).
3. Put the keys in `.env` (`RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`) and set `PAYMENT_MODE=razorpay`.
4. Never mark an order paid from the browser redirect alone.

---

## REST API

JSON endpoints used by the frontend (session auth plus CSRF header for writes):

| Method | Path | Who | Purpose |
|--------|------|-----|---------|
| GET | `/api/menu?q=&category=&diet=&min_price=&max_price=&sort=` | anyone | Menu search |
| POST | `/api/quote` | anyone | Price a set of lines (builder) |
| GET | `/api/budget-suggestions?budget=100` | anyone | Budget tiffins |
| GET | `/api/cart` | customer | Cart and server quote |
| POST | `/api/cart/add` | customer | `{"lines":[{"kind":"item","food_item_id":3,"portion":"Large","quantity":2}], "fulfilment_type":"takeaway"}` |
| PATCH/DELETE | `/api/cart/items/<id>` | customer | Change quantity or remove |
| POST | `/api/cart/meta` | customer | Fulfilment, date, slot, notes |
| POST/DELETE | `/api/cart/coupon` | customer | Apply or remove a coupon |
| POST | `/api/checkout/quote` | customer | Quote for a pincode, address or date, plus which time slots are open that day |
| POST | `/api/favorites` | customer | Save a favourite tiffin |
| GET | `/api/orders/<id>/status` | owner / staff | Live tracking |
| GET | `/api/notifications/count` | logged in | Unread count |
| GET | `/api/admin/analytics` | admin | Chart data |
| GET | `/kitchen/orders` | kitchen / admin | Kitchen board feed |
| POST | `/kitchen/orders/<id>/status` | kitchen / admin | `{"status":"accepted"}` |

---

## Running the tests

```bash
pip install -r requirements.txt
python -m pytest -q
```

There are 100 tests. Each runs on its own copy of a freshly seeded temporary database, so your `instance/tiffin.db` is never touched. Coverage includes:
* registration and login, and role access (customer vs kitchen vs admin, anonymous);
* customers can't view or cancel others' orders or use others' addresses;
* kitchen can't perform admin operations or cancel orders;
* server-side pricing ignores tampered prices; negative, zero or oversize quantities are rejected; unavailable items can't be ordered;
* portion pricing, cart updates, delivery charges and zones;
* budget suggestions never exceed the budget, with an alternative offered when the budget is too low;
* coupon rules: percent/fixed, minimum order, expiry, start date, usage limits, new-customer and subscription-only;
* checkout, demo payments (never "paid"), the full status lifecycle, inventory deduction and restoration, cancellation rules, and reorder at current prices;
* subscriptions: exact meal counts, pause/resume, skip/unskip, idempotent order generation, and the database blocking duplicate meals;
* admin food CRUD, upload validation, inventory purchase/reduce, dashboard and finance calculations, and CSV reports;
* business rules (`test_business_rules.py`): pausing doesn't lose today's meal; repeated pause/resume doesn't add meals; refunds cover exactly the cancelled meals; staff-cancelled subscription meals are replaced; renewal happens only once; subscribers can't switch to dearer packages; subscription revenue is earned per meal served; cancelling returns exactly the stock deducted and reverts popularity; small budgets use Small portions; portion price order and plan default package are validated;
* recommendations and reorder (`test_recommendations.py`): picks come from history, are orderable, varied and priced by the server; unavailable items are never suggested; new customers get a fallback; "complete your meal" fills missing parts; the reorder preview flags price changes and unavailable items; replace-cart reorder uses today's prices; no access to another customer's order or favourite; saved combos and renaming; open slots match the server's slot validation; free-delivery gap; coupon hints match real coupon validation;
* a smoke test that renders every page for every role.

---

## Deploying to production

### Render (one-click Blueprint)

`render.yaml` defines a Python web service (gunicorn) and a PostgreSQL database.

1. Push this folder to a GitHub repository. `.env`, `instance/` and uploads are git-ignored.
2. On render.com, go to **New → Blueprint** and pick the repository.
3. Render asks for `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `KITCHEN_EMAIL` and `KITCHEN_PASSWORD`. Passwords need 10+ characters with letters and numbers. `SECRET_KEY` is generated automatically.
4. Deploy. On first start, `gunicorn.conf.py` runs `bootstrap.py` once, before the workers start. It:
   * creates the tables;
   * loads the menu catalogue (items, portions, recipes, packages, specials, plans, delivery zones, coupons and an opening-stock estimate);
   * creates the two staff accounts.

   It never creates demo accounts, sample customers or sample orders, and re-running it only adds what's missing.

Notes:
* **Free web service:** it sleeps after about 15 minutes idle, so the first request after that takes around a minute.
* **Free PostgreSQL:** Render expires it after 30 days. Upgrade it or move to another Postgres provider to keep data.
* **Uploaded images:** admin photo uploads go to the instance's local disk, which Render wipes on every deploy and restart. Seeded illustrations are in git and unaffected. For permanent uploads, add a Render disk (paid) or object storage.

### Any other host

1. Set `APP_ENV=production`, a strong `SECRET_KEY`, `DATABASE_URL` (PostgreSQL recommended; `postgres://` URLs are converted for psycopg 3), `AUTO_SEED=0`, plus `ADMIN_EMAIL`/`ADMIN_PASSWORD`.
2. Run `python bootstrap.py` once. Then serve over HTTPS with `gunicorn wsgi:app -c gunicorn.conf.py` (Linux), or `waitress-serve --call app:create_app` (Windows).
3. Behind a reverse proxy, production mode trusts one hop of `X-Forwarded-*` headers (ProxyFix), so HTTPS URLs and secure cookies work.
4. `PAYMENT_MODE=demo` keeps online payments **simulated** and clearly labelled. Integrate a real gateway before taking real online payments (see above).

---

## Known limitations

* **Payments are simulated.** No gateway is integrated (see above).
* **Delivery tracking is status-based.** There is no live GPS or map. Riders are entered by name and phone; there is no rider app.
* **Notifications are in-app only.** No SMS, email or WhatsApp is sent.
* **Food images are illustrations** generated by `seed.py`. Upload real photos for a live menu.
* The kitchen board and tracking page **poll** every 10 seconds rather than using WebSockets.
* Single kitchen, single city (Gurugram), timezone fixed to IST, opening hours 10:00–22:00 (configurable in `config.py`).
* The wallet holds refund and goodwill **credits**. It cannot be topped up with money.
* Daily-special costs are per-plate estimates (no recipe), so they don't deduct inventory.
