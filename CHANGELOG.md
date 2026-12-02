# Changelog

Lessons from running the production version, anonymised. Each entry says what changed and why.

## 2026-11-16 - Daily call cap removed for third-party lookups
The first version also capped third-party lookups per day. The cap was removed: every paid
call is already metered per day in the cost log, so spend stays visible, and the kill switch
that turns all lookups off is kept.

## 2026-10-30 - Read-only lookups on the third-party APIs, keys kept on the server
The operator wanted to run the same provider lookups the system uses from Claude in the
browser without pasting keys into a chat. The server now adds each provider's key from its own
environment and scrubs every server key out of the reply. Each provider has an allowlist of
endpoints, so sending email, posting messages and CRM writes are refused. One environment
switch turns all of it off.

## 2026-10-26 - Exact counts alongside the row cap
With replies capped at 200 rows, "how many contacts does this client have" could read 200
when the answer was larger. A count-only mode now returns the exact number without returning
the rows.

## 2026-10-22 - Sign-in with Google and an allowlist replaces the secret URL
The first connector URL carried a long access token. A URL is easy to paste into the wrong
place, and anyone holding it could add it to their own Claude account. Access moved to the
OAuth flow claude.ai supports: Google sign-in, only allowlisted and verified emails, a 1-hour
access token and a 30-day refresh token that rotates, hashes only in the database, and a
kill switch. The old URL token was then switched off.

## 2026-10-21 - Read-only MCP server and live inbox reads
Added a hand-written MCP server so the operator can ask Claude about clients, suggestions,
outcomes and costs. Every tool only reads; a test fails if the tool module contains a write
call. Replies are capped at 200 rows, secret columns are dropped, and every call is logged.
The same day, mailbox tools were added that read a client's Gmail and Calendar live with a
read-only scope, drop drafts, flag bulk mail and store nothing.
