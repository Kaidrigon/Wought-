
import { useState } from "react";
import type { FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { ArrowRight, Eye, EyeOff } from "lucide-react";

import { API_BASE_URL } from "../services/api/api";
import { setAuthToken } from "../platform";
import AuthShell from "./auth/AuthShell";
import AuthInput from "./auth/AuthInput";

export default function LoginPage() {
    const navigate = useNavigate();
    const location = useLocation();

    const registrationSuccess =
        location.state?.registered === true;

    const [email, setEmail] = useState("");
    const [password, setPassword] = useState("");

    const [showPassword, setShowPassword] = useState(false);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState("");

    const handleLogin = async (event: FormEvent<HTMLFormElement>) => {
        event.preventDefault();

        if (loading) return;

        setError("");

        const normalizedEmail = email.trim().toLowerCase();

        if (!normalizedEmail.endsWith("@gmail.com")) {
            setError("Please use a valid Gmail address.");
            return;
        }

        if (!password) {
            setError("Please enter your password.");
            return;
        }

        setLoading(true);

        try {
            const response = await fetch(`${API_BASE_URL}/login`, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                },
                body: JSON.stringify({
                    email: normalizedEmail,
                    password,
                }),
            });

            const data = await response.json();

            if (!response.ok) {
                throw new Error(
                    data.detail || "Unable to sign in. Please try again."
                );
            }

            if (!data.access_token) {
                throw new Error("The server did not return an access token.");
            }

            setAuthToken(data.access_token);

            navigate("/cinema", { replace: true });
        } catch (err) {
            setError(
                err instanceof Error
                    ? err.message
                    : "Something went wrong. Please try again."
            );
        } finally {
            setLoading(false);
        }
    };

    return (
        <AuthShell
            eyebrow="MEMBER ACCESS"
            title="Welcome back."
            description="Your next questionable viewing decision is waiting."
            footer={
                <>
                    New around here?{" "}
                    <Link to="/register" className="auth-footer__link">
                        Create an account
                    </Link>
                </>
            }
        >
            <form className="auth-form" onSubmit={handleLogin}>
                {registrationSuccess && (
                    <div className="auth-success" role="status">
                        <span className="auth-success__indicator" />
                        Account created successfully. You can sign in now.
                    </div>
                )}

                <AuthInput
                    label="Email address"
                    name="email"
                    type="email"
                    value={email}
                    placeholder="you@gmail.com"
                    autoComplete="email"
                    required
                    maxLength={254}
                    onChange={(value) => setEmail(value)}
                />

                <AuthInput
                    label="Password"
                    name="password"
                    type={showPassword ? "text" : "password"}
                    value={password}
                    placeholder="Enter your password"
                    autoComplete="current-password"
                    required
                    maxLength={128}
                    onChange={(value) => setPassword(value)}
                    rightSlot={
                        <button
                            type="button"
                            className="auth-field__action"
                            onClick={() => setShowPassword((current) => !current)}
                            aria-label={
                                showPassword ? "Hide password" : "Show password"
                            }
                        >
                            {showPassword ? (
                                <EyeOff size={17} />
                            ) : (
                                <Eye size={17} />
                            )}
                        </button>
                    }
                />

                {error && (
                    <div className="auth-error" role="alert">
                        <span className="auth-error__indicator" />
                        {error}
                    </div>
                )}

                <button
                    type="submit"
                    className="auth-submit"
                    disabled={loading}
                >
                    <span>
                        {loading ? "SIGNING YOU IN..." : "SIGN IN"}
                    </span>

                    {!loading && <ArrowRight size={17} />}

                    {loading && <span className="auth-spinner" />}
                </button>

                <p className="auth-form__note">
                    By continuing, you agree to absolutely nothing surprising.
                </p>
            </form>
        </AuthShell>
    );
}
