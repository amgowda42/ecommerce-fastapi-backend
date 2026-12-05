# Ecommerce Backend â€” FastAPI + PostgreSQL

FastAPI ecommerce backend with cookie-based JWT authentication, product catalog,
cart, and order workflows.

## Setup

```bash
# 1. Create and activate a virtualenv
python -m venv venv
source venv/bin/activate      # Windows: venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Copy env file and set JWT_SECRET_KEY and REDIS_URL
cp .env.example .env

# 4. Start Postgres and Redis
docker compose up -d

# 5. Apply database migrations
python -m alembic upgrade head

# 6. Run the API
uvicorn app.main:app --reload
```

Docs at http://localhost:8000/docs (Swagger UI won't show cookie auth working
correctly by default â€” test with curl/Postman/your frontend instead, see below).

## Auth flow

| Endpoint             | Method | What it does                                                        |
|-----------------------|--------|-----------------------------------------------------------------------|
| `/auth/signup`         | POST   | Create a user (hashes password with bcrypt)                          |
| `/auth/login`          | POST   | Verify credentials, set `access_token` + `refresh_token` cookies     |
| `/auth/refresh`        | POST   | Atomically consumes the refresh token and rotates both cookies       |
| `/auth/logout`         | POST   | Revokes the refresh token and clears both cookies                    |
| `/auth/me`             | GET    | Reads `access_token` cookie, returns the current user                |

## Catalog API

| Endpoint | Methods | Access |
|----------|---------|--------|
| `/categories` | GET, POST | Public read; admin-only write |
| `/categories/{category_id}` | GET, PATCH, DELETE | Public read; admin-only write |
| `/products` | GET, POST | Public read; admin-only write |
| `/products/{product_id}` | GET, PATCH, DELETE | Public read; admin-only write |
| `/cart` | GET, DELETE | Login required |
| `/cart/items` | POST | Login required |
| `/cart/items/{item_id}` | PATCH, DELETE | Login required |
| `/orders/checkout` | POST | Login required |
| `/orders` | GET | Login required; own orders only |
| `/orders/{order_id}` | GET | Login required; own orders only |
| `/orders/{order_id}/cancel` | POST | Login required; own pending orders only |
| `/orders/{order_id}/payment` | POST | Login required; creates/reuses an expiring Razorpay payment order |
| `/orders/{order_id}/payment/verify` | POST | Login required; verifies and captures a Razorpay payment |

Product listing supports `category_id`, `offset`, and `limit` query parameters.
Only active products appear in public product reads. Category deletion is
rejected while products are assigned to it. Product and category slugs must be
unique. Admin-only operations use the user's `is_admin` flag; provisioning an
admin must be done through a trusted database or deployment process.

Each user has one persistent cart. Adding an existing product increases its
quantity; cart changes validate current stock but do not reserve inventory.
Cart totals use current product prices, and checkout must recheck both price
and stock. A product cannot be deleted while it is referenced by a cart.

Checkout snapshots the shipping address, product names, and prices into an
order. It creates an unpaid `pending` order, atomically decrements stock, and
empties the cart. Cancelling a pending order restores stock. A successful
Razorpay payment changes its status to `paid`. Tax and shipping charges are not
implemented yet.

**Razorpay payments**

Set `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` in `.env` using Razorpay test
credentials before enabling checkout payments. The API creates a Razorpay order
for the pending backend order and returns the public key ID, provider order ID,
amount in paise, and currency. The frontend completes Razorpay Checkout and
sends `razorpay_order_id`, `razorpay_payment_id`, and `razorpay_signature` to
the verification endpoint. The backend validates the signature, confirms the
provider order/amount/currency, captures authorized payments, and marks the
order `paid` only after Razorpay reports it captured. Payment sessions expire
after 15 minutes. Never expose the key secret to a frontend or commit it.

This integration does not yet include Razorpay webhooks, refunds, tax, or
shipping charges; use test credentials until those production workflows are
implemented and configured.

Refresh tokens carry unique IDs and are stored in Redis's revocation set until
their original expiry. Refresh atomically revokes the presented token before
issuing a replacement, so a replayed token is rejected. Logout revokes the
refresh token and clears the cookies. Existing access tokens remain valid until
their short expiry; Redis must be available for the API to start and handle
refresh/logout requests.
The Compose Redis service is exposed on `localhost:6380` (container port
`6379`); `REDIS_URL` in `.env` should use `redis://localhost:6380/0`.

**Cookie details**
- `access_token`: httpOnly, ~15 min, path `/` (sent on every request)
- `refresh_token`: httpOnly, ~7 days, path `/auth` only (never leaves the auth routes)
- `secure` flag turns on automatically when `ENVIRONMENT=production`
- Your frontend must call these with `credentials: "include"` (fetch) or
  `withCredentials: true` (axios), and CORS `allow_origins` in `app/main.py`
  must list your exact frontend origin (not `*`) for cookies to work cross-origin.

**Testing with curl** (cookie jar keeps the cookies between calls):
```bash
curl -c cookies.txt -X POST http://localhost:8000/auth/signup \
  -H "Content-Type: application/json" \
  -d '{"email":"a@test.com","full_name":"A Test","password":"password123"}'

curl -c cookies.txt -b cookies.txt -X POST http://localhost:8000/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"a@test.com","password":"password123"}'

curl -b cookies.txt http://localhost:8000/auth/me
```

## Project structure

```
app/
  core/       config.py (env settings), security.py (hashing + JWT)
  db/         database.py (async engine/session), base.py (declarative base)
  models/     SQLAlchemy models (user, category, product, cart, order, payment)
  schemas/    Pydantic request/response models
  api/        auth, categories, products, cart, orders, and authentication dependencies
  main.py     app + CORS + router registration
alembic/      async-aware migration environment and schema migrations
```

## Original roadmap (catalog work is now implemented)
1. `app/models/product.py`, `category.py` â€” with `app/api/products.py`, `categories.py`
2. `app/models/cart.py`, `cart_item.py` â€” cart tied to `current_user`
3. `app/models/order.py`, `order_item.py` â€” checkout, DB transactions
3. Redis-based refresh-token revocation for effective logout
5. Role-based access control (`is_admin` is already on the User model â€” add an
   `require_admin` dependency next to `get_current_user`)

## Previous remaining modules (orders are now implemented)
1. `app/models/order.py`, `order_item.py` — checkout and transactional order creation
2. Redis-based refresh-token revocation for effective logout

## Remaining production gaps
1. Razorpay webhooks and payment reconciliation
2. Refund workflow
3. Tax and shipping-charge calculation

## Running tests

The integration tests require a dedicated PostgreSQL database and Redis logical
database. They refuse to use the application database, migrate only
`ecommerce_test_db`, and clear that database plus Redis DB 1 before and after
each test. Do not put production data in either test resource.

```bash
docker compose up -d db redis
docker compose exec -T db createdb -U postgres ecommerce_test_db
source .venv/Scripts/activate
python -m pip install -r requirements-dev.txt
export TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/ecommerce_test_db
export TEST_REDIS_URL=redis://localhost:6380/1
python -m pytest -q
```

Create `ecommerce_test_db` once; if it already exists, skip the `createdb`
command. Update the test URL credentials if you changed the Compose PostgreSQL
password.
