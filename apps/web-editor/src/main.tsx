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

// Chat uses bundled Inter and Noto Sans Bengali. Keep optional display and
// writing fonts off the critical path, including when Google Fonts is slow.
window.addEventListener("load", () => {
  const fonts = document.createElement("link");
  fonts.rel = "stylesheet";
  fonts.href = "https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700;800&family=Manrope:wght@400;500;600;700;800&family=Noto+Serif+Bengali:wght@400;500;600;700&display=swap";
  document.head.appendChild(fonts);
}, { once: true });
