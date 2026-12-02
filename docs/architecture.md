# Architecture

Production runs this as one route inside the main Flask service on DigitalOcean App Platform,
reading Supabase Postgres with read-only queries, signing users in with Google OAuth, and
writing to the system's activity feed. This repo swaps Supabase for SQLite and a JSON file,
serves the routes from a small WSGI app, and ships fixtures plus real Google, Gmail and
Serper adapters.

## Sign-in (the claude.ai connector flow)

```mermaid
%%{init: {"htmlLabels": false, "flowchart": {"htmlLabels": false}}}%%
flowchart LR
    C["Claude<br/>(custom<br/>connector)"] -->|"no pass"| M["Where to<br/>sign in"]
    M --> REG["Register<br/>Claude"]
    REG --> OK1{"Return<br/>address is<br/>Claude's?"}
    OK1 -->|"no"| X1["Refuse"]
    OK1 -->|"yes"| GO["Sign in<br/>(Google)"]
    GO --> OK2{"Verified and<br/>on the<br/>allowlist?"}
    OK2 -->|"no"| X2["No code"]
    OK2 -->|"yes"| CODE["One-time<br/>code"]
    CODE --> PK{"Proof key<br/>matches?"}
    PK -->|"no"| X3["No pass"]
    PK -->|"yes"| PASS["1-hour pass,<br/>30-day<br/>renewal"]
    PASS --> DB[("Hashes<br/>only")]
```

1. **Where to sign in.** A call with no pass gets a refusal that names the metadata
   documents. Claude reads them to learn the sign-in, token and registration addresses.
2. **Register Claude.** Claude registers itself. Only claude.ai, claude.com or localhost return
   addresses are accepted.
3. **Sign in with Google.** The authorize step requires a proof key (PKCE, S256) and sends the
   user to Google. Only a Google-verified email on the allowlist gets a one-time code, which
   lasts 5 minutes. The whole sign-in must finish within 15 minutes.
4. **Exchange the code.** The code is swapped for a 1-hour access token and a 30-day refresh
   token, after the proof key is checked. A refresh token is replaced each time it is used;
   if an old one comes back, the whole family is revoked.
5. **Hashes only.** Codes and tokens are stored as SHA-256 hashes. Removing someone from the
   allowlist cuts their live tokens at once, and a kill switch revokes everything.

All lifetimes above are production values.

## Answering a question

```mermaid
%%{init: {"htmlLabels": false, "flowchart": {"htmlLabels": false}}}%%
flowchart LR
    Q["Question<br/>+ pass"] --> V{"Pass valid<br/>and email<br/>allowed?"}
    V -->|"no"| R["Refuse"]
    V -->|"yes"| T["Run a<br/>read-only<br/>tool"]
    T --> D[("Client<br/>data")]
    T --> IN["Live inbox<br/>(Gmail)"]
    T --> API["Other APIs,<br/>key added<br/>here"]
    T --> S["Hide<br/>secrets, cap<br/>the rows"]
    S --> LOG[("Activity<br/>log")]
    S --> A["Answer"]
```

- **Tools.** Five demo tools, one or two of each kind production has: client and contact
  lookups, outcome counts, a live mailbox search, and a third-party lookup.
- **Live inbox.** Read at the moment of the question with the client's own read-only token;
  drafts and scheduled messages are dropped, and mail with more than 20 recipients or a
  mailing-list header is flagged as bulk (production value). Nothing is stored; the log keeps
  the tool and the query only.
- **Other APIs.** Each provider has an allowlist of method and path pairs. The server adds the
  key from its environment, calls the provider, and removes the key from the reply. An
  environment switch turns all of them off.
- **Limits.** At most 200 rows per reply, at most 4,000 characters per cell and 200,000 per
  reply (production values).
- **Log.** One activity row per tool call, whether it succeeds or not.

## Protocol

MCP Streamable HTTP, stateless: one POST carries one JSON-RPC message (or a batch) and gets
JSON back. Four methods are implemented: `initialize`, `ping`, `tools/list`, `tools/call`.
Notifications get an empty 202. Every tool is listed with `readOnlyHint: true`.
