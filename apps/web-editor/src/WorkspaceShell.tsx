import { lazy, Suspense } from "react";
import RukhHome from "./RukhHome";
import PolicyPage from "./PolicyPage";
import "./rukh-home.css";
import { getWorkspaceAppRoute } from "./appRoutes.mjs";
import { isChatEntry } from "./coworker/temporaryChatClient";
import "./coworker/workspace.css";
import "./coworker/coworker-entry.css";
import "../../coworker/src/styles.css";
import "../../../packages/design-system/src/tokens.css";

import "./coworker/approved-design.css";

const CoworkerStandalone = lazy(() => import("../../coworker/src/App"));
const WritingStandalone = lazy(() => import("../../editor/src/App"));
const TemporaryChat = lazy(async () => {
  const { initBotId } = await import("botid/client/core");
  initBotId({ protect: [{ path: "/api/chat", method: "POST", advancedOptions: { checkLevel: "basic" } }] });
  return import("./coworker/TemporaryChat");
});

export default function WorkspaceShell() {
  if (import.meta.env.RUKH_TEMPORARY_CHAT === true && typeof window !== "undefined" && isChatEntry(window.location)) {
    return <Suspense fallback={<p className="cw-loading" role="status">Opening chat…</p>}><TemporaryChat /></Suspense>;
  }
  const coworkerEnabled = import.meta.env.VITE_COWORKER_ENABLED !== "false";
  const route = getWorkspaceAppRoute(
    typeof window === "undefined" ? "/" : window.location.pathname,
    coworkerEnabled,
  );

  if (route === "policy") return <PolicyPage kind={typeof window !== "undefined" && window.location.pathname.replace(/\/+$/, "") === "/privacy" ? "privacy" : "terms"} />;

  if (route === "coworker") {
    return (
      <Suspense fallback={<p className="cw-loading" role="status">Opening Rukh AI Coworker…</p>}>
        <CoworkerStandalone />
      </Suspense>
    );
  }

  if (route === "writing") {
    return (
      <Suspense fallback={<p className="cw-loading" role="status">Opening Rukh AI Writing Assistant…</p>}>
        <WritingStandalone />
      </Suspense>
    );
  }

  return <RukhHome coworkerEnabled={coworkerEnabled} />;
}
