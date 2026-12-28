import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App.tsx";

import { ThemeProvider } from "./providers/ThemeProvider";
import { initializeAndroidBridge } from "./platform";

import "./styles/globals.css";

// Safe no-op on web; wires native back button & status bar inside Capacitor Android.
initializeAndroidBridge();

createRoot(document.getElementById("root")!).render(
    <StrictMode>
    <BrowserRouter>
        <ThemeProvider>
            <App />
        </ThemeProvider>
    </BrowserRouter>
</StrictMode>
);