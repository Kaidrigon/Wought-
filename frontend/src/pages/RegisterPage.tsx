
import { useState } from "react";
import type { FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
    ArrowRight,
    Check,
    Eye,
    EyeOff,
    X,
} from "lucide-react";

import { API_BASE_URL } from "../services/api/api";
import AuthShell from "./auth/AuthShell";
import AuthInput from "./auth/AuthInput";

export default function RegisterPage() {
    const navigate = useNavigate();

    const [username, setUsername] = useState("");
    const [email, setEmail] = useState("");
    const [password, setPassword] = useState("");
    const [confirmPassword, setConfirmPassword] = useState("");

    const [showPassword, setShowPassword] = useState(false);
    const [showConfirmPassword, setShowConfirmPassword] = useState(false);

    const [loading, setLoading] = useState(false);
    const [error, setError] = useState("");

    const requirements = [
        {
            label: "At least 8 characters",
            valid: password.length >= 8,
        },
        {
            label: "One uppercase letter",
            valid: /[A-Z]/.test(password),
        },
        {
            label: "One lowercase letter",
            valid: /[a-z]/.test(password),
        },
        {
            label: "One number",
            valid: /\d/.test(password),
        },
    ];

    const handleRegister = async (event: FormEvent<HTMLFormElement>) => {
        event.preventDefault();

        if (loading) return;

        setError("");

        const normalizedEmail = email.trim().toLowerCase();
        const normalizedUsername = username.trim();

        if (!normalizedUsername) {
            setError("Please enter a username.");
            return;
        }

        if (!normalizedEmail.endsWith("@gmail.com")) {
            setError("Only Gmail accounts are currently accepted.");
            return;
        }

        if (password.length < 8 || password.length > 128) {
            setError("Your password must be between 8 and 128 characters.");
            return;
        }

        if (!/[A-Z]/.test(password)) {
            setError("Your password needs at least one uppercase letter.");
            return;
        }

        if (!/[a-z]/.test(password)) {
            setError("Your password needs at least one lowercase letter.");
            return;
        }

        if (!/\d/.test(password)) {
            setError("Your password needs at least one number.");
            return;
        }

        if (password !== confirmPassword) {
            setError("Your passwords do not match.");
            return;
        }

        setLoading(true);

        try {
            const response = await fetch(`${API_BASE_URL}/register`, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                },
                body: JSON.stringify({
                    username: normalizedUsername,
                    email: normalizedEmail,
                    password,
                }),
            });

            const data = await response.json();

            if (!response.ok) {
                throw new Error(
                    data.detail || "Unable to create your account. Please try again."
                );
            }

            navigate("/login", {
                replace: true,
                state: { registered: true },
            });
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
            eyebrow="NEW MEMBERSHIP"
            title="Make yourself at home."
            description="One account. Several questionable entertainment choices."
            footer={
                <>
                    Already have an account?{" "}
                    <Link to="/login" className="auth-footer__link">
                        Sign in
                    </Link>
                </>
            }
        >
            <form className="auth-form" onSubmit={handleRegister}>
                <AuthInput
                    label="Username"
                    name="username"
                    type="text"
                    value={username}
                    placeholder="What should we call you?"
                    autoComplete="username"
                    required
                    maxLength={100}
                    onChange={(value) => setUsername(value)}
                />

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
                    placeholder="Create a password"
                    autoComplete="new-password"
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

                <div className="auth-password-requirements">
                    <span className="auth-password-requirements__title">
                        PASSWORD REQUIREMENTS
                    </span>

                    <div className="auth-password-requirements__grid">
                        {requirements.map((requirement) => (
                            <div
                                className={`auth-password-requirement ${
                                    requirement.valid ? "is-valid" : ""
                                }`}
                                key={requirement.label}
                            >
                                {requirement.valid ? (
                                    <Check size={13} />
                                ) : (
                                    <X size={13} />
                                )}

                                <span>{requirement.label}</span>
                            </div>
                        ))}
                    </div>
                </div>

                <AuthInput
                    label="Confirm password"
                    name="confirmPassword"
                    type={showConfirmPassword ? "text" : "password"}
                    value={confirmPassword}
                    placeholder="Enter your password again"
                    autoComplete="new-password"
                    required
                    maxLength={128}
                    onChange={(value) => setConfirmPassword(value)}
                    rightSlot={
                        <button
                            type="button"
                            className="auth-field__action"
                            onClick={() =>
                                setShowConfirmPassword((current) => !current)
                            }
                            aria-label={
                                showConfirmPassword
                                    ? "Hide password"
                                    : "Show password"
                            }
                        >
                            {showConfirmPassword ? (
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
                        {loading ? "CREATING YOUR ACCOUNT..." : "CREATE ACCOUNT"}
                    </span>

                    {!loading && <ArrowRight size={17} />}

                    {loading && <span className="auth-spinner" />}
                </button>

                <p className="auth-form__note">
                    Currently accepting Gmail accounts only.
                </p>
            </form>
        </AuthShell>
    );
}
