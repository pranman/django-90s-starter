# Security

Report a suspected vulnerability privately to the repository owner through GitHub private vulnerability reporting when available. Keep credentials, verification links, personal information and exploit details out of public issues.

## Deployment boundaries

- Start from a clean checkout. Never deploy the local development database, message files, test fixtures or generated development environment. Keep secrets in your hosting provider’s secret manager.
- Use explicit hostnames, a canonical HTTPS origin and a private database and cache. Trust forwarded headers only when the edge strips client values and sets its own. Restrict direct access to the upstream application.
- Keep debug mode off, scope staff permissions and restrict admin access at your infrastructure boundary. Shared cache throttling complements upstream request limits. Use separate accounts and credentials for testing and production.
- Scrub tokens, query strings and email addresses from proxy, application and exception logs. Back up and test recovery of the database and signing material. Maintain a procedure for reapplying deletion and unsubscribe records after restoration.
- Schedule maintenance for dependencies, provider versions and test coverage. Audit the pinned packages again before deployment. A passing build does not certify a particular deployment.
- Rotate exposed credentials at their issuer and investigate access promptly. Plan signing-key changes before replacing them. Newsletter suppression, unsubscribe links, sessions and signed preferences can be affected.

Never commit `.env`, mail previews or provider credentials. Never send real customer data from an integration test.
