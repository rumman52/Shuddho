import React from "react";
import { prepareAuthLocation } from "@rukh/auth/location";
import { prepareLiveGoogleReturn } from "./coworker/liveGoogle";
import ReactDOM from "react-dom/client";
import "./styles.css";
import "../../editor/src/styles.css";
import WorkspaceShell from "./WorkspaceShell";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { initializeRukhTheme } from "./lib/theme";

prepareLiveGoogleReturn(import.meta.env.VITE_SUPABASE_URL);
prepareAuthLocation(import.meta.env.VITE_SUPABASE_URL, import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY);
initializeRukhTheme();

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ErrorBoundary>
      <WorkspaceShell />
    </ErrorBoundary>
  </React.StrictMode>
);
