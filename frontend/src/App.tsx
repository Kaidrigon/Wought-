
import {
    lazy,
    Suspense,
    useCallback,
    useEffect,
    useState,
} from "react";

import { useLocation } from "react-router-dom";

import { Analytics } from "@vercel/analytics/react";

import { isNativePlatform } from "./platform";

import "./App.css";

/*
 * Split the main application into its own chunk.
 */
const loadAppContent = () =>
    import("./AppContent");

const AppContent = lazy(loadAppContent);

/*
 * Load the opening experience separately.
 */
const CorporateOrientation = lazy(
    () => import("./pages/CorporateOrientation")
);

export default function App() {
    const [openingActive, setOpeningActive] =
        useState(true);

    const location = useLocation();

    const isAuthRoute =
        location.pathname === "/login" ||
        location.pathname === "/register";

    /*
     * Start downloading AppContent while the
     * opening experience is running.
     *
     * This prevents a noticeable loading pause
     * after the user clicks Continue.
     */
    useEffect(() => {
        if (!isAuthRoute) {
            void loadAppContent().catch((error) => {
                console.error(
                    "Failed to preload application:",
                    error
                );
            });
        }
    }, [isAuthRoute]);

    /*
     * Authentication pages bypass the opening.
     */
    useEffect(() => {
        if (isAuthRoute) {
            setOpeningActive(false);
        }
    }, [isAuthRoute]);

    const handleOpeningComplete = useCallback(() => {
        setOpeningActive(false);
    }, []);

    return (
        <>
            <Suspense
                fallback={
                    <div
                        role="status"
                        aria-label="Loading Wought+"
                        style={{
                            position: "fixed",
                            inset: 0,
                            zIndex: 9999,
                            background: "#0a0a0a",
                        }}
                    />
                }
            >
                {openingActive && !isAuthRoute ? (
                    <CorporateOrientation
                        onComplete={handleOpeningComplete}
                    />
                ) : (
                    <AppContent />
                )}
            </Suspense>

            {!isNativePlatform() && <Analytics />}
        </>
    );
}
