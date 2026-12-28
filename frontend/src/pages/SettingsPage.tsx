
import { useNavigate } from "react-router-dom";
import { LogOut, ShieldCheck, Settings } from "lucide-react";

import { clearAuthToken } from "../platform";

import "./SettingsPage.css";

export default function SettingsPage() {
    const navigate = useNavigate();

    const handleLogout = () => {
        clearAuthToken();

        navigate("/login", {
            replace: true,
            state: { loggedOut: true },
        });
    };

    return (
        <main className="settings-page">
            <div className="settings-page__header">
                <span className="settings-page__eyebrow">
                    WOUGHT+ / ACCOUNT
                </span>

                <h1>Settings</h1>

                <p>
                    Your account. Your preferences.
                    The usual administrative nonsense.
                </p>
            </div>

            <section className="settings-panel">
                <div className="settings-panel__heading">
                    <div className="settings-panel__icon">
                        <Settings size={21} />
                    </div>

                    <div>
                        <h2>Account</h2>
                        <p>Manage your account access.</p>
                    </div>
                </div>

                <div className="settings-account-status">
                    <div className="settings-account-status__icon">
                        <ShieldCheck size={20} />
                    </div>

                    <div>
                        <strong>You're signed in</strong>
                        <span>
                            Your Wought+ account session is active.
                        </span>
                    </div>

                    <span className="settings-status-dot" />
                </div>

                <div className="settings-panel__divider" />

                <div className="settings-logout">
                    <div>
                        <h3>Sign out</h3>
                        <p>
                            End your current session on this device.
                        </p>
                    </div>

                    <button
                        type="button"
                        className="settings-logout__button"
                        onClick={handleLogout}
                    >
                        <LogOut size={17} />
                        <span>Log out</span>
                    </button>
                </div>
            </section>

            <p className="settings-page__footer">
                WOUGHT+ ACCOUNT SERVICES
                <span> / </span>
                TEMPORARY INTERFACE
            </p>
        </main>
    );
}
