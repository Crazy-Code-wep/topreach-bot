# TopReach Account Marketplace

The account marketplace is implemented as an isolated subsystem in `api/account_market.py`. It does not use the SMM service catalog or supplier order flow.

## Required production configuration

- `TOPREACH_ENCRYPTION_SECRET`: required, at least 32 characters. The application derives a Fernet key from this value and uses it to encrypt every credential payload before it is written to Redis.
- `CRON_SECRET`: required, at least 32 characters. This is also used by the existing supplier status schedule. Vercel sends it as a Bearer token to the scheduled escrow endpoint.

Do not rotate `TOPREACH_ENCRYPTION_SECRET` after listings have been stored. Existing encrypted credentials cannot be decrypted with a replacement key unless a migration is performed.

The Vercel schedule calls `/account-market-escrow-release` every 15 minutes. The endpoint only releases orders whose original 24-hour deadline has passed and which have no open dispute. The Redis Lua transition is idempotent, so duplicate schedule invocations cannot release the same order twice.

## Redis namespaces

All marketplace data is stored under `topreach:account_market:`, including:

- listings and status indexes;
- orders and held/disputed indexes;
- encrypted credential payloads;
- commission and settings records;
- separate immutable reserve, release, and refund ledger events.

The buyer wallet remains the existing `topreach:user:<id>` wallet. Reserve, release, and refund operations update the existing EGP/USD wallet buckets in Redis Lua scripts using integer cents. Released seller earnings are credited to the shared `earnings` field, keyed by currency.

## Important operational limitation

The current TopReach repository does not contain a seller cash-out workflow. Marketplace earnings are recorded and shown in the user's account, but this implementation does not initiate or approve external payouts. A payout method and workflow must be selected before advertising seller withdrawals or opening the marketplace for unrestricted public sales.
