# Known limits

What Evlet does not do today, in one place. Each feature page lists its own limits too.

- Create, read, update, delete, typed queries, and explicit additive/rename/index
  migrations are supported. Explicit `DropField` and `DeleteModel` require `--allow-destructive` and the
  migration backup safeguards; arbitrary field-type conversions remain unsupported.
  Startup rejects schema drift. See [migrations](migrations.md).
- Local accounts and backend model/record/field permissions are implemented.
  A bare `Application(database)` without `auth` is unauthenticated; keep development
  servers on loopback. Company sign-in is optional ([OIDC](../guides/oidc-sign-in.md)); email
  recovery is not provided.
- Currency uses exact six-place stored amounts and configured currency display/rounding
  precision; it does not convert exchange rates. `currency=` selects the code to show ([currencies](../guides/currencies.md#where-a-currency-fields-code-comes-from)). The Playground
  is a persistence example, not a ledger or payment processor.
- Email is a bounded text field; browser email validation is convenience only.
- Lists, counts, search, filters, and relationship choices use bounded server queries.
  Text search uses SQLite ASCII case folding. Browser integer actions require safe integers.
- Forms, lists, and details are generated from renderer-neutral Python metadata.
  The production bundle contains only Evlet's own UI framework and screens; it has
  no runtime dependencies. Extend the browser with [pages of your own](../guides/custom-pages.md)
  and app [frontends](../concepts/routing.md#frontends). No performance or scalability
  guarantees are claimed ([performance and limits](../operations/performance.md)).
