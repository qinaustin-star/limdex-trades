# Security and private data

Do not commit runtime configuration, browser cookies, API keys, TOTP
secrets, Discord credentials, webhooks, account inventories, recipient
lists or application logs. Runtime folders are excluded by .gitignore.

Run tests in disposable copies with blank configuration. Dry-run trading
is not an offline mode: production startup and preparation can still
contact external services. Screenshot fixtures use simulated responses.

If a credential has been uploaded, revoke or rotate it. Deleting the
current file does not remove it from existing Git history.

Report security concerns privately to the repository owner. Do not post
credentials or personal account data in issues or pull requests.
