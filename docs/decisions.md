# Design decisions

## 1. Hand-written, stateless protocol

**Choice.** Implement the four JSON-RPC methods a tool-calling client needs, by hand, as one
POST in and one JSON reply out. No sessions, no streaming.

**Why.** The official SDK needs a newer Python and is async, while the host is an ordinary
synchronous web app. Four methods fit in one small module that is easy to read and test.

**Trade-off.** Protocol changes have to be followed by hand, and features that need a stream
(server-sent progress, server-initiated requests) are not available.

## 2. OAuth sign-in with an allowlist, not a secret in the URL

**Choice.** Run the OAuth flow claude.ai supports: dynamic registration limited to Claude's
return addresses, PKCE, Google sign-in, an email allowlist, short access tokens and rotating
refresh tokens, stored as hashes.

**Why.** A secret URL works for whoever holds it, including anyone who adds it to their own
Claude account. A sign-in is bound to a person and can be cut off for one person at once.

**Trade-off.** A small authorization server to run and test, and a sign-in step for the user.

## 3. Read-only by construction, checked by a test

**Choice.** Tools read from read-only sources, write methods simply do not exist, and a test
parses the tool modules and fails on any write-like call or SQL write keyword.

**Why.** Giving an assistant client data is only acceptable if it cannot change anything. A
failing test is a stronger promise than a code review comment.

**Trade-off.** Any write, even a harmless one, needs a separate, deliberate path outside this
server. The activity log and the token table are written by modules the tools cannot reach.

## 4. Live reads that store nothing

**Choice.** Mailbox tools read the client's mail at the moment of the question and return it
in the reply only. The log keeps the tool and the query, never message content.

**Why.** A copy of a client's mail in a second place is a second place to protect. Reading
live also means the answer is never stale.

**Trade-off.** Every question costs a round trip to the mail provider, and the same question
asked twice reads the mail twice.

## 5. Provider keys stay on the server

**Choice.** A third-party lookup names a provider, a path and parameters. The server adds the
key, checks the path against the provider's allowlist, and removes the key from the reply.

**Why.** A key pasted into a chat is a leaked key. Keeping it in the server's environment means
the model never sees it, and the allowlist is what keeps "lookups only" true.

**Trade-off.** Each new provider or endpoint needs a code change to be allowed, and paid
lookups still spend credits, so they are metered.
