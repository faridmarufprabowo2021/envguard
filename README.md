# envguard

Zero-dependency `.env` validator, linter, secret-safe differ, and `.env.example` template generator written in pure Python.

## Features

- **`check`** — Validate `.env` against `.env.example` and/or a JSON schema (detects missing keys, empty values, undocumented variables, duplicates, and typed values).
- **`scan`** — Lint a standalone `.env` file for syntax errors, duplicate keys, placeholder values (`changeme`, `your_..._here`), weak secrets, trailing whitespace, unquoted spaces, and `DEBUG=true` in production.
- **`diff`** — Compare two `.env` files cleanly while masking secrets and URL credentials by default (`--reveal` when needed).
- **`example`** — Generate a sanitized `.env.example` from `.env`, stripping secrets and URL passwords while preserving comments and layout.
- **Inline Annotations** — Annotate `.env.example` comments with `@type <int|float|bool|port|url|email|json|enum(a,b,c)>`, `@optional`, and `@nonempty`.
- **CI Ready** — `--format json`, `--strict`, `--no-color` (also respects `NO_COLOR`), and standard exit codes.

## Requirements

- Python 3.10+ (zero external runtime dependencies)

## Installation

```bash
git clone https://github.com/faridmarufprabowo2021/envguard.git
cd envguard
pip install -e .
```

Or run directly without installing:

```bash
python3 -m envguard --help
```

## Usage

### 1. Validate `.env` against `.env.example`

Add optional type/rule annotations directly in `.env.example`:

```dotenv
# @type port
PORT=3000

# @type url
# @nonempty
DATABASE_URL=

# @type enum(development,staging,production)
NODE_ENV=development

# @optional
SENTRY_DSN=
```

Run validation:

```bash
envguard check --env .env --example .env.example
envguard check --env .env --schema .env.schema.json --strict --format json
```

### 2. Lint a `.env` file

```bash
envguard scan --env .env
envguard scan --env .env --strict
```

### 3. Secret-safe diff

```bash
envguard diff .env.example .env
envguard diff .env.staging .env.prod --mask-all
envguard diff .env.staging .env.prod --reveal --format json
```

### 4. Generate a sanitized `.env.example`

```bash
envguard example --env .env --output .env.example
envguard example --env .env --preserve-non-secrets --placeholder hint --stdout
```

## Exit Codes

| Code | Meaning |
| --- | --- |
| `0` | Clean (no errors; and no warnings when `--strict` is set) |
| `1` | Validation or lint findings failed the check |
| `2` | Invalid arguments or missing input file |

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE).
