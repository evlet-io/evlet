# Custom pages

A model needs nothing about screens. An app can write its own pages, in any framework or none, each with the layout its
people need, and leave the rules to the server: values, totals, permissions, states and errors all come from the API.

The Playground's Quotes page is a complete example: the model in `examples/playground/quotes.py`, the page in
`examples/playground/quotes/`, at `http://localhost:8000/quotes`.

## Serve a page

Put the built files in a folder of the app package and declare a static [frontend](../concepts/routing.md#frontends):

```python
from evlet import Frontend

quotes = Frontend("quotes", kind="static", dist="quotes", path="/quotes", title="Quotes")
```

Scripts must be files: the page's Content-Security-Policy allows no inline script. Relative addresses in `index.html`
work at any mount path.

## The browser client

```js
import { connect, promptOf, ConflictError, ValidationError } from '/assets/evlet-client.js';

const evlet = connect();
const { user } = await evlet.session();
if (!user) location.assign('/login?next=/quotes');
```

`/assets/evlet-client.js` is one file with no dependencies, and its address does not change between releases. It is
served on desk and portal hosts, not on [public websites](hosts-and-realms.md#public-websites). A bundler should leave it alone (`external`), so the page
always gets the client of the running version. It sends the CSRF token and the other headers a write needs.

| Call | Does |
|---|---|
| `session()`, `login(username, password)`, `logout()` | Who is signed in. `session()` or `login()` must come before the first write |
| `list(model, {q, filters, orderBy, limit, offset})` | One page: `{items, total}` |
| `search(model, {q, link, values})` | Options for a picker: `[{id, title, subtext}]` |
| `get(model, id)` | `{data, etag}`. Keep the `etag`: it names the version being edited |
| `create(model, values)`, `update(model, id, changes, etag)`, `remove(model, id, etag)` | Writes. The answer is the saved record and its new `etag` |
| `move(model, id, key, etag, values)` | A [state rule](states-and-moves.md), such as `send` |
| `action(model, id, name, values, etag)` | A [model action](actions.md) |
| `service(name, values)` | An `@api` function |
| `prompt(ticket, 'check' or 'submit', values)` | Answers a [prompt](prompts.md) |
| `preview(model, show, {delay, failed})` | Totals and errors while somebody types ([below](#totals-while-somebody-types)) |
| `watch(changed, {model, id})` | Live updates ([below](#live-updates)) |
| `request(method, path, {body, query, ifMatch, file})` | Any other route of the [HTTP API](../reference/http-api.md) |
| `config` | The page's config block: `base`, `realm`, `theme` and the rest ([Frontends and routing](../concepts/routing.md#frontends)) |

Money and decimals are strings (`"1250.00"`), dates are `YYYY-MM-DD`, and ids are text. Rows of a Table go under
`children`: a saved row with its `id`, a new one with a `_key` of your own.

## Buttons

A record says what this person may do with it now, so a page never repeats the rules: `_moves` and `_actions` list each
button's `key` or `name`, its `label` and whether it is `allowed`, `_locked` says the fields are read only, and a move's
`remark` says whether it asks for one.

```js
const { data, etag } = await evlet.get('quote', id);
for (const move of data._moves.filter(item => item.allowed)) addButton(move.label, () => evlet.move('quote', id, move.key, etag));
```

An action may ask for more first. `promptOf(answer)` is that prompt or `null`; draw a form for it and submit the values:

```js
const prompt = promptOf((await evlet.action('quote', id, 'extend', {}, etag)).data);
if (prompt) await evlet.prompt(prompt.ticket, 'submit', { valid_until: '2027-03-01' });
```

`promptOf` also reads the answer of a service and of a submit, which may ask for a next prompt.

## Totals while somebody types

Calculate in the model's [`derive()`](derived-values.md), and let the page ask for the result. `preview` returns a function
to call on every input. It waits until typing pauses, sends the unsaved values to
[`POST /api/_draft/{model}`](../reference/http-api.md#previewing-a-draft), and drops an answer that later typing has overtaken. Nothing is saved.

```js
const preview = evlet.preview('quote', ({ values, errors, states }) => showTotals(values, errors));
form.addEventListener('input', () => preview(formValues(), quoteId));
```

Call `preview.stop()` when the form is saved or left.

## Errors

Every failed call throws an `ApiError` with a `message` to show, a `status` and a `kind`.

- `ValidationError` (422): `fields` maps each path, such as `title` or `lines.a.qty`, to its message. A message for the
  whole form is under `_form`.
- `ConflictError` (409, 412, 428): the record changed since it was read, or the move is no longer available. Read it
  again before saving.
- `retryable` is true when trying again later may work: no connection, or a busy server.

## Live updates

```js
const stop = evlet.watch(({ items, reset }) => reload(), { model: 'quote' });
```

`changed` gets the records that changed as `{model, id, deleted}`, never their values: read them again. `reset` means some
changes were missed, so reload everything shown. All watches of a page share one connection, with polling when it is
refused, and it closes when the last one stops. After sign-out, or on a sub-host, which serves no events, updates stop
with a warning in the console. See [Live updates](live-updates.md).
