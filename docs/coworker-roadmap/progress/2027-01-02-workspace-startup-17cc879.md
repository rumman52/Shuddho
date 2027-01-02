# CW-07 · Keep chat editable during startup

## Task contract

- A signed-in visitor saw a disabled composer for roughly a minute. The free API took 64 seconds from process launch to readiness. Two external font stylesheets also blocked first render.
- Base is main at 17cc87956a1bc1244327027d4aef9b4643a2245c. The work branch is fix/workspace-startup-17cc879.
- In apps/web-editor, index.html and src/WorkspaceShell.tsx provide startup feedback and a manual reload if the entry script or a route stalls. src/main.tsx loads optional fonts after page load. Remove blocking imports from src/styles.css and packages/design-system/src/tokens.css.
- In src/coworker, CoworkerWorkspace.tsx splits secondary views and avoids cancelling an in-flight profile on focus. CoworkerEntry.tsx and ConversationWorkspace.tsx accept local drafts while connecting. An explicit saved thread keeps its identity. A draft started on the welcome screen cannot silently attach to the latest thread.
- Reuse the existing auth client, profile, conversation list and per-account permissions. The free tier does not need worker capability discovery. Saved conversation polling starts after the initial list. Keep server authorization, request deadlines, cancellation, quota and explicit send requirements. No queued sends, background keep-alive, extra credentials, new services or backend changes.
- If a read fails, preserve the draft and use existing retry controls. Keep submissions disabled until access and history are ready. Restoring the previous frontend build rolls back this change without a data migration.

## Verification

- Five regression cases failed on the original code. Tests cover delayed session restoration, history arriving after typing, explicit thread selection, focus during startup and unnecessary worker requests in CoworkerGate.test.tsx, conversationUsability.test.tsx and workspaceAccess.test.tsx.
- npm run test --workspace @shuddho/web-editor passed 554 tests. npm run build:web-editor passed with synthetic public auth configuration. The Coworker JavaScript chunk fell from approximately 446 to 170 kB before compression.
- The Chromium suite in test/authentication-browser.test.mjs passed 25 tests, including a stalled stylesheet, delayed reads in both orders on phone and desktop, and a blocked entry module followed by manual recovery.
- The free API can still take a minute to wake before it accepts a message. An unsent signed-in draft is in memory and can be lost on a full page reload.
- Record the reviewed revision and deployment checks on the PR. Verify the public workspace and its account controls on the deployed revision. This change activates no new capabilities.
