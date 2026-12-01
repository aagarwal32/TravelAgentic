# Email verification and password recovery

**Password signup.** Registration reserves the username and email and sends a verification link. Both password-login endpoints require verification. The mailbox holder also enters the signup password so opening an unsolicited message cannot activate a password someone else chose. A mailbox holder who lacks that password can choose their own through recovery.

**Links.** Verification lasts 24 hours and reset lasts 30 minutes. Each link contains a user ID for lookup and 32 random bytes of secret. The database stores the SHA-256 digest and expiry for each purpose. Redemption compares digests in constant time and conditionally updates the row. A resend replaces the previous link for that purpose. Successful verification, reset, or Google takeover clears both links.

**Browser and session behavior.** Links use a configured frontend origin and a URL fragment so HTTP requests and referrer headers omit the secret. The page clears the fragment from browser history and submits the token only when the user submits the form. Password changes advance the account’s credential version, ending existing cookie and bearer sessions. The user signs in again.

**Recovery privacy.** Every valid reset request gets the same HTTP 202 and message. Account lookup and delivery run after the response. Pending and verified password accounts can recover. A Google-only account continues to use Google. Registration retains its existing duplicate-account response.

**Google ownership.** A signed Google identity with verified email can claim a pending account directly for Gmail or Workspace. The transaction clears the old password and links, retains the account ID, and binds the Google subject. For an external mailbox, Google’s claim may describe a previous owner. The current owner can reset by email and then link with their new password. Verified password accounts always require their password for linking. [Google ID token guidance](https://developers.google.com/identity/gsi/web/guides/verify-google-id-token)

**Mail delivery.** Development and tests default to console delivery, which prints working links. In deployment set `EMAIL_BACKEND=smtp`, an HTTPS `AUTH_PUBLIC_URL`, the sender, and SMTP settings from the [backend environment example](../backend/.env.example). SMTP uses certificate-checked STARTTLS or implicit TLS through Python’s standard library. Delivery runs in-process after commit. If delivery fails or the process stops before sending, the user can request another link.

**Migration.** Stop the old backend, back up the database, and run `python -m scripts.migrate_email_verification` from `backend/` before restarting. The migration verifies existing rows once and keeps new signups pending on subsequent runs. Existing sessions begin at credential version zero. Fresh databases get the schema at startup.

**Throttling.** This branch has no shared authentication rate limiter. Email request endpoints can send repeatedly and should be included in the throttling work tracked in O11.
