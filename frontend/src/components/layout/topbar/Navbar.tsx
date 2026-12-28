import { Search, CircleUserRound, LogIn } from "lucide-react";
import { NavLink } from "react-router-dom";

import Logo from "../../ui/Logo";
import NavigationLinks from "../../navigation/NavigationLinks";
import { useTheme } from "../../../providers/ThemeProvider";
import { getAuthToken } from "../../../platform";

import "./Navbar.css";

export default function Navbar() {
    const { section } = useTheme();

    const isAuthenticated = Boolean(getAuthToken());

    return (
        <header className="navbar">

            <div className="navbar__left">
                <Logo />
            </div>

            <div className="navbar__center">
                <NavigationLinks />
            </div>

            <div className="navbar__right">

                <NavLink
                    to={`/${section}/search`}
                    className="navbar__icon-button"
                    aria-label="Search"
                    title="Search"
                >
                    <Search
                        size={20}
                        strokeWidth={2.2}
                    />
                </NavLink>

                <NavLink
                    to={isAuthenticated ? "/settings" : "/login"}
                    className="navbar__avatar"
                    aria-label={
                        isAuthenticated
                            ? "Account settings"
                            : "Log in"
                    }
                    title={
                        isAuthenticated
                            ? "Account settings"
                            : "Log in"
                    }
                >
                    {isAuthenticated ? (
                        <CircleUserRound
                            size={21}
                            strokeWidth={1.8}
                        />
                    ) : (
                        <LogIn
                            size={21}
                            strokeWidth={1.8}
                        />
                    )}
                </NavLink>

            </div>

        </header>
    );
}
