
import {
    useCallback,
    useEffect,
    useState,
} from "react";

import { useLocation } from "react-router-dom";

import { Analytics } from "@vercel/analytics/react";
import CorporateOrientation from "./pages/CorporateOrientation";
import AppContent from "./AppContent";

import "./App.css";

export default function App() {
    const [openingActive, setOpeningActive] = useState(true);

    const location = useLocation();

    const isAuthRoute =
        location.pathname === "/login" ||
        location.pathname === "/register";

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
            {openingActive && !isAuthRoute ? (
                <CorporateOrientation
                    onComplete={handleOpeningComplete}
                />
            ) : (
                <AppContent />
            )}

            <Analytics />
        </>
    );
}
