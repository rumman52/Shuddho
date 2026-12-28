import React from "react";
import { prepareAuthLocation } from "@rukh/auth/location";
import { createRoot } from "react-dom/client";
import "@rukh/design-system/tokens.css";
import "../../web-editor/src/coworker/workspace.css";
import "../../web-editor/src/coworker/coworker-entry.css";
import "./styles.css";
import App from "./App";
import WorkspaceShell from "../../web-editor/src/WorkspaceShell";
import { getStandaloneAppRoute } from "../../web-editor/src/appRoutes.mjs";
import { initializeRukhTheme } from "../../web-editor/src/lib/theme";

import "../../web-editor/src/coworker/approved-design.css";

prepareAuthLocation(import.meta.env.VITE_SUPABASE_URL, import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY);
initializeRukhTheme();

const root = document.getElementById("root");
if (!root) throw new Error("Rukh AI Coworker root element is missing.");
const route = getStandaloneAppRoute(window.location.pathname);
createRoot(root).render(<React.StrictMode>{route === "default" || route === "coworker" ? <App /> : <WorkspaceShell />}</React.StrictMode>);
