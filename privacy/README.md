# Privacy operations

This starter provides a request queue, consent checks and draft notices. The operator still needs to choose lawful processing, retention periods and procedures for each market.

## Before launch

- Set `PRIVACY_CONTACT_EMAIL` to a monitored mailbox and `DJANGO_SITE_URL` to the public HTTPS origin. Check receipt of account and privacy emails. In development, treat console output and local mail files as private.
- Complete [the privacy notice](templates/privacy/policy.html), [cookie notice](templates/privacy/cookies.html) and [terms](templates/privacy/terms.html). Check controller details, payment and cancellation terms, rights, recipients, international transfers, retention, effective dates and any service-specific rules. Publish reviewed versions before taking signups or payments.
- Give designated staff the `privacy.review_erasure` permission. It grants the ability to erase member accounts. Use separate named staff accounts, protect the admin, and check the queue daily even if there are no email alerts.
- Keep a restricted case register with reference, response due date, reviewer, reasons, communications and any follow-up deadlines. Minimise personal data in that register and set its own retention period. The Django case loses its account link when closed.

## Consent and measurement

On a first visit, the cookie dialog shows **Essential** as always on. **Analytics** and **Marketing** are independent, initially off choices. Visitors can save either, both or neither even when no provider is enabled. No optional tracking runs by default. The footer reopens **Cookie settings**. Test refusal, consent, withdrawal and later activation of providers before launch. Review the [ICO guidance on managing consent](https://ico.org.uk/for-organisations/direct-marketing-and-privacy-and-electronic-communications/guidance-on-the-use-of-storage-and-access-technologies/how-do-we-manage-consent-in-practice/) for use in the UK.

- Leave `ANALYTICS_ENABLED` off until you integrate an analytics provider and update the notices. The starter includes the preference and permission check only.
- Advertising measurement requires `ADVERTISING_ENABLED` plus the relevant provider switch, `GOOGLE_ADS_ENABLED` or `META_CAPI_ENABLED`, and provider configuration. Keep newsletter subscription and tracking permissions separate. A purchase, sign-in or newsletter signup never counts as an opt-in.
- Use `privacy.services.current_consent(request).analytics` or `.advertising` for active browser permission. Reserve `.analytics_selected` and `.advertising_selected` for displaying saved preferences. For delayed advertising events, check `can_track(user_id, consent_id)` at dispatch. Neither a cookie alone nor the existence of a receipt establishes permission.
- Add your app's ordinary GET pages, such as `"planner:index"`, to `APP_PAGE_NAMES` in [config/settings.py](../config/settings.py). One registration enables the automatic cookie dialog and return links for the new page. Use only named routes without path parameters. The dialog also appears on the newsletter signup page when enabled. Legal notices, full-page settings and signed links stay readable without an automatic dialog.
- The consent form rebuilds local return paths on display and submission. Sign-in and signup can preserve `next`, and the region selector can preserve `back`, only for a single registered destination, the plans page or the profile. The form discards other query data, campaign identifiers, private paths and tokens.
- Archive each published notice and increase `NOTICE_VERSION` in [services.py](services.py) when changing purposes, recipients or what gets shared. The revision includes the site origin, debug and Stripe modes, enabled Google Ads customer and action IDs, Meta pixel ID, purpose switches and `TRACK_SUBSCRIPTION_RENEWALS`. Changes invalidate previous grants and queued conversions. Credential rotation leaves consent intact. Increase the version too if a disabled provider should require fresh permission when re-enabled.
- A signed, HTTP-only cookie remembers refusal, inactive selections or a receipt ID for 180 days. If all selected services are inactive, choices stay in the browser, bound to the notice revision. They have no receipt ID and cannot authorise tracking. An active opt-in creates a receipt expiring after 180 days. Changing choices while signed in revokes all prior grants for that account. A fresh grant applies to the current browser. Withdrawing removes associated local advertising records. Handle any required action for previously sent reports with the relevant providers.
- Exclude secrets, email tokens, full query strings, tracking identifiers and request bodies from web server, CDN and application logs. Check third-party scripts and proxies independently. The consent checks apply to application code that uses them.

## Handling a deletion request

1. **Record the request.** Members can use **Profile → Data deletion** after signing in and confirming their password when prompted. Also accept requests outside the form. Handle non-members, inaccessible accounts, representatives and older email addresses through a verified support process. Record the original receipt date. For the UK, act promptly and normally respond within one calendar month. Check identity, extension and exception rules for the case. [ICO right to erasure](https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/individual-rights/individual-rights/right-to-erasure/).
2. **Check the case.** Open **Admin → Privacy → Erasure requests**. A pending request revokes linked grants and prevents new Checkout attempts. The member can withdraw while it is open. Verify the request is still current before irreversible external steps. A withdrawal cannot restore records already removed.
3. **Resolve billing first.** Requesting erasure does not cancel a subscription. Agree on renewals, outstanding access and any refund. Review each linked Stripe customer, expire open Checkout links and resolve subscriptions in the correct Stripe mode. Sync local state after changes with `python manage.py sync_billing --customer cus_…`. An active status, remaining paid access or a checkout in progress blocks local erasure. Follow up on holds promptly.
4. **Handle external records.** Check Stripe, Resend, newsletter deliveries, Google, Meta, exports, file storage, support records, logs and any other recipients. Make required processor requests and record how you handled each. Isolate any legally required records, document the basis and review date, and keep backup copies inaccessible to normal use until replacement. Reapply erasures before serving restored data. See [GDPR articles 12, 17 and 19](https://eur-lex.europa.eu/eli/reg/2016/679/oj/eng/).
5. **Communicate and resolve.** Explain any exclusions, retention and complaint or appeal options directly. In **Review request**, confirm the checks, choose full erasure, limited retention or refusal, then submit. Limited retention also deletes the local account. Keep any required records separately before proceeding. Staff access must be transferred and removed before erasing staff accounts. A reviewer cannot decide their own case.
6. **Verify delivery.** The application attempts acknowledgment and closure notices. Check delivery independently. If a send fails, use the restricted case register for manual follow-up and mark the notification handled in the queue. A successful API submission alone cannot establish delivery.

Approved erasure runs in a database transaction. It clears local billing records, removes linked advertising data, suppresses existing newsletter records for verified addresses, redacts user and email address entries in Django admin history, removes indexed database sessions and deletes the user with cascading records. It does not create newsletter records for non-subscribers. A protected relationship blocks the transaction. Review [erasure.py](erasure.py) when adding apps, file storage or session backends. Test both the rollback and successful path with an unrelated user's data present.

## Retention jobs

Preview `python manage.py prune_privacy` before scheduling. Once you have approved the retention periods, run these commands daily and monitor failures.

```sh
python manage.py prune_privacy --apply --closed-days 90
python manage.py clearsessions
python manage.py dispatch_conversions --prune
```

The first job removes expired permission receipts and closed case references older than the selected number of days. It skips pending requests and unresolved notification failures. The 90-day setting is a starter default. The other jobs clear expired Django sessions and stale advertising records respectively. Review retention separately for newsletter suppression fingerprints, delivery records, logs, backups and external providers.
