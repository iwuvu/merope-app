import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import { App } from "./App";
import { currentView } from "./lib/tauri";

const view = currentView();
if (view === "halo" || view === "pill" || view === "palette" || view === "onboarding" || view === "island" || view === "ask" || view === "voice" || view === "chat") {
  document.documentElement.classList.add("overlay");
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App view={view} />
  </StrictMode>,
);
