# Ecommerce FastAPI Backend

A REST API for an online store, built with FastAPI, PostgreSQL, and Redis.

## Features

- Cookie-based JWT authentication with refresh-token rotation and revocation
- Product and category catalog with admin-only write access
- User-owned carts with stock validation
- Checkout, order history, cancellation, and inventory updates
- Razorpay payment order creation and server-side payment verification
- Alembic database migrations and isolated API/database tests

## Technology

- Python 3.12+
- FastAPI and Pydantic
- SQLAlchemy async ORM with PostgreSQL
- Redis for refresh-token revocation
- Alembic for database migrations
- Docker Compose for local PostgreSQL and Redis

## Local setup

The commands below use Git Bash on Windows. Docker Desktop must be running.

```bash
git clone https://github.com/amgowda42/ecommerce-fastapi-backend.git
cd ecommerce-fastapi-backend

python -m venv .venv
source .venv/Scripts/activate
python -m pip install -r requirements.txt

cp .env.example .env
```

Edit `.env` before starting the application:

- Keep `DATABASE_URL` and `REDIS_URL` aligned with your local Docker services.
- Replace `JWT_SECRET_KEY` with a strong random value. For example:
  `python -c "import secrets; print(secrets.token_urlsafe(48))"`
- Razorpay credentials are optional until you enable payments. Use test-mode
  keys and keep the secret key out of source control.

The Compose file uses local-development credentials and must not be used as-is
for production.

Start the services, apply migrations, and run the API:

```bash
docker compose up -d db redis
python -m alembic upgrade head
python -m uvicorn app.main:app --reload
```

The API is available at `http://localhost:8000`. Interactive OpenAPI docs are
at `http://localhost:8000/docs`.

## Admin account

Sign up through `POST /auth/signup`, then promote the account in your local
development database using a trusted database session:

```bash
docker compose exec -T db psql -U postgres -d ecommerce_db \
  -c "UPDATE users SET is_admin = TRUE WHERE email = 'admin@example.com';"
```

Replace the example email with the account you registered. Do not expose an
admin-promotion mechanism through a public API.

## API overview

| Area | Endpoints | Access |
|---|---|---|
| Authentication | `POST /auth/signup`, `/auth/login`, `/auth/refresh`, `/auth/logout`; `GET /auth/me` | Signup/login public; user routes use cookies |
| Categories | `GET /categories`, `GET /categories/{id}` | Public |
| Categories | `POST /categories`, `PATCH /categories/{id}`, `DELETE /categories/{id}` | Admin |
| Products | `GET /products`, `GET /products/{id}` | Public; inactive products are hidden |
| Products | `POST /products`, `PATCH /products/{id}`, `DELETE /products/{id}` | Admin |
| Cart | `GET /cart`, `DELETE /cart`, `POST /cart/items`, `PATCH` or `DELETE /cart/items/{id}` | Authenticated user; own cart only |
| Orders | `POST /orders/checkout`, `GET /orders`, `GET /orders/{id}`, `POST /orders/{id}/cancel` | Authenticated user; own orders only |
| Payments | `POST /orders/{id}/payment`, `POST /orders/{id}/payment/verify` | Authenticated order owner |

Product listing accepts `category_id`, `offset`, and `limit`. Admin access is
controlled by the user's `is_admin` flag.

## Authentication and cookies

- Login sets an HTTP-only access cookie and refresh cookie.
- The access cookie is sent to API routes; the refresh cookie is scoped to
  `/auth`.
- Refresh tokens are rotated and tracked in Redis to prevent replay.
- Logout revokes the refresh token. Existing access tokens remain usable until
  their short expiry.
- Redis must be available when the API starts.
- Browser clients must send credentials (`credentials: "include"` for `fetch`
  or `withCredentials: true` for Axios). Configure CORS with your exact
  frontend origin; do not use `*` with credentials.

## Razorpay test flow

Configure `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` in `.env` with test-mode
credentials. Never send the key secret to the frontend.

1. Create a backend order with `POST /orders/checkout`.
2. Start or reuse its payment session with `POST /orders/{id}/payment`.
3. Use the returned public key ID, Razorpay order ID, amount (in paise), and
   currency to open Razorpay Checkout in your frontend.
4. Send `razorpay_order_id`, `razorpay_payment_id`, and `razorpay_signature`
   from the Checkout result to `POST /orders/{id}/payment/verify`.

The backend verifies the signature and checks payment status with Razorpay.
Orders become `paid` only after a captured payment is confirmed. Payment
sessions expire after 15 minutes. The provider flow is covered with mocked
gateway calls in tests; configure test credentials to exercise Razorpay itself.

## Database migrations

Apply all migrations with:

```bash
python -m alembic upgrade head
```

Create a migration after changing models with:

```bash
python -m alembic revision --autogenerate -m "describe the schema change"
```

Review generated migration files before applying them. Do not edit migrations
that have already been applied to a shared database. The current migration
series creates the catalog, cart, order, and payment tables.

## Tests

Tests require a dedicated PostgreSQL database and Redis logical database. They
clear the test database and Redis DB 1 before and after each test. Never point
these settings at development or production data.

GitHub Actions runs this suite on pushes and pull requests targeting `main`.

Start the local services and create the test database once:

```bash
docker compose up -d db redis
docker compose exec -T db createdb -U postgres ecommerce_test_db
```

If `ecommerce_test_db` already exists, skip the `createdb` command. Then set
the test URLs and run the suite:

```bash
export TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/ecommerce_test_db
export TEST_REDIS_URL=redis://localhost:6380/1

python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Update the test database URL if you changed the local PostgreSQL credentials.

## Project layout

```text
app/
  api/        FastAPI routes and dependencies
  core/       Settings, security, and Razorpay integration
  db/         SQLAlchemy base and async database session
  models/     SQLAlchemy models
  schemas/    Pydantic request and response schemas
  main.py     FastAPI application and router registration
alembic/      Migration environment and schema revisions
tests/        API, payment, and migration tests
```

## Not yet implemented

- Razorpay webhooks and payment reconciliation
- Refunds
- Tax and shipping-charge calculation

Before deploying, also configure production secrets, HTTPS, database and Redis
access controls, and frontend-specific CORS origins. Do not use the development
credentials from Docker Compose in production.
