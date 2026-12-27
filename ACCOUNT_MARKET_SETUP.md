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


## Seller earnings withdrawals

Seller cash-out uses a manual review workflow; it does not send money automatically.

- Sellers can open **Earnings & withdrawals**, enter an amount, and provide a payout destination (for example, a wallet or bank account reference).
- Payout destination details are encrypted with `TOPREACH_ENCRYPTION_SECRET` before storage. If encryption is unavailable, the request is rejected without reserving funds.
- A Redis Lua transaction atomically moves the requested amount from available `earnings` to `earnings_held`. Top-up funds are never eligible for withdrawal.
- Admins review pending requests in the marketplace admin dashboard. **Mark paid** must only be used after the transfer has actually been completed. Rejecting a request returns the held amount to the seller's earnings balance.
- Each decision is atomic and idempotent. A request cannot be paid or refunded twice; payout reserve/paid/refund events are recorded separately in the marketplace ledger.
- The admin must verify the recipient details and execute the transfer outside the bot. The bot only records the admin's confirmation; it is not connected to an automatic payout provider.

Keep `ACCOUNT_MARKET_PAYOUTS_ENABLED` unset until the payout workflow, operating procedures, and production configuration have been reviewed. Setting it to `true` enables marketplace sales and purchases; it is not required merely to inspect existing earnings or submit a withdrawal request.
