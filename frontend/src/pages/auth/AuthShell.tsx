
import type { ReactNode } from "react";
import { motion, useReducedMotion } from "framer-motion";
import { Link } from "react-router-dom";

import AuthBackground from "./AuthBackground";
import "./Auth.css";

interface AuthShellProps {
    eyebrow: string;
    title: string;
    description: string;
    children: ReactNode;
    footer: ReactNode;
}

export default function AuthShell({
    eyebrow,
    title,
    description,
    children,
    footer,
}: AuthShellProps) {
    const shouldReduceMotion = useReducedMotion();

    return (
        <main className="auth-page">
            <AuthBackground />

            <div className="auth-page__content">
                <motion.header
                    className="auth-brand"
                    initial={
                        shouldReduceMotion
                            ? false
                            : {
                                  opacity: 0,
                                  y: -12,
                              }
                    }
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ duration: 0.7 }}
                >
                    <Link
                        to="/login"
                        className="auth-brand__link"
                        aria-label="Wought Plus"
                    >
                        <span className="auth-brand__name">
                            WOUGHT<span>+</span>
                        </span>

                        <span className="auth-brand__caption">
                            ENTERTAINMENT, RECONSIDERED.
                        </span>
                    </Link>
                </motion.header>

                <motion.section
                    className="auth-card"
                    initial={
                        shouldReduceMotion
                            ? false
                            : {
                                  opacity: 0,
                                  y: 24,
                                  scale: 0.985,
                              }
                    }
                    animate={{
                        opacity: 1,
                        y: 0,
                        scale: 1,
                    }}
                    transition={{
                        duration: 0.8,
                        delay: 0.1,
                        ease: [0.22, 1, 0.36, 1],
                    }}
                >
                    <div className="auth-card__heading">
                        <span className="auth-eyebrow">
                            <span className="auth-eyebrow__dot" />
                            {eyebrow}
                        </span>

                        <h1>{title}</h1>

                        <p>{description}</p>
                    </div>

                    <div className="auth-card__body">
                        {children}
                    </div>

                    <div className="auth-card__footer">
                        {footer}
                    </div>
                </motion.section>

                <motion.footer
                    className="auth-bottom"
                    initial={
                        shouldReduceMotion
                            ? false
                            : {
                                  opacity: 0,
                              }
                    }
                    animate={{ opacity: 1 }}
                    transition={{ delay: 0.5, duration: 0.8 }}
                >
                    <span>WOUGHT+ NETWORK</span>
                    <span>ALL SIGNALS RESERVED.</span>
                </motion.footer>
            </div>
        </main>
    );
}
