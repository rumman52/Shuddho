import { lazy, Suspense } from "react";
import RukhHome from "./RukhHome";
import PolicyPage from "./PolicyPage";
import NotFoundPage from "./NotFoundPage";
import "./rukh-home.css";
import { getWorkspaceAppRoute } from "./appRoutes.mjs";
import "./coworker/workspace.css";
import "./coworker/coworker-entry.css";
import "../../coworker/src/styles.css";
import "../../../packages/design-system/src/tokens.css";

import "./coworker/approved-design.css";

const CoworkerStandalone = lazy(() => import("../../coworker/src/App"));
const WritingStandalone = lazy(() => import("../../editor/src/App"));

function OpeningApp({ name }: { name: string }) {
  return <p className="cw-loading" role="status">
    Opening Rukh AI {name}…{" "}
    <a className="rukh-startup-reload" href="">Taking too long? Reload the page</a>
  </p>;
}

export default function WorkspaceShell() {
  const coworkerEnabled = import.meta.env.VITE_COWORKER_ENABLED !== "false";
  const route = getWorkspaceAppRoute(
    typeof window === "undefined" ? "/" : window.location.pathname,
    coworkerEnabled,
  );

  if (route === "policy") return <PolicyPage kind={typeof window !== "undefined" && window.location.pathname.replace(/\/+$/, "") === "/privacy" ? "privacy" : "terms"} />;
  if (route === "not-found") return <NotFoundPage />;

  if (route === "coworker") {
    return (
      <Suspense fallback={<OpeningApp name="Coworker" />}>
        <CoworkerStandalone />
      </Suspense>
    );
  }

  if (route === "writing") {
    return (
      <Suspense fallback={<OpeningApp name="Writing Assistant" />}>
        <WritingStandalone />
      </Suspense>
    );
  }

  return <RukhHome coworkerEnabled={coworkerEnabled} />;
}
