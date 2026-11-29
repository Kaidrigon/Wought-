
import "./NavItem.css";

import { NavLink } from "react-router-dom";

type NavItemProps = {
    label: string;
    path: string;
};

function CinemaInsignia() {
    return (
        <svg
            className="nav-insignia nav-insignia--cinema"
            viewBox="0 0 48 48"
            fill="none"
            xmlns="http://www.w3.org/2000/svg"
        >
            <g className="cinema-insignia__outer">
                <path
                    d="M24 3.5 A20.5 20.5 0 0 1 44.5 24"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                />
                <path
                    d="M44.5 24 A20.5 20.5 0 0 1 24 44.5"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                />
                <path
                    d="M24 44.5 A20.5 20.5 0 0 1 3.5 24"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                />
                <path
                    d="M3.5 24 A20.5 20.5 0 0 1 24 3.5"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                />
            </g>

            <g className="cinema-insignia__segments">
                <path
                    d="M24 10 L24 17"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                />
                <path
                    d="M38 24 L31 24"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                />
                <path
                    d="M24 38 L24 31"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                />
                <path
                    d="M10 24 L17 24"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                />
            </g>

            <circle
                className="cinema-insignia__lens"
                cx="24"
                cy="24"
                r="8"
                stroke="currentColor"
                strokeWidth="1.8"
            />

            <circle
                cx="24"
                cy="24"
                r="2.5"
                fill="currentColor"
            />
        </svg>
    );
}

function AnimeInsignia() {
    return (
        <svg
            className="nav-insignia nav-insignia--anime"
            viewBox="0 0 48 48"
            fill="none"
            xmlns="http://www.w3.org/2000/svg"
        >
            <path
                className="anime-insignia__outer"
                d="M24 3.5 L44 39 L4 39 Z"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinejoin="round"
            />

            <path
                className="anime-insignia__inner"
                d="M24 13 L35 33 L13 33 Z"
                stroke="currentColor"
                strokeWidth="1.6"
                strokeLinejoin="round"
            />

            <path
                className="anime-insignia__signal"
                d="M16 24 H32"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
            />

            <circle
                className="anime-insignia__core"
                cx="24"
                cy="24"
                r="2.5"
                fill="currentColor"
            />

            <path
                d="M10 11 L6.5 7.5 M38 11 L41.5 7.5 M24 45 V41"
                stroke="currentColor"
                strokeWidth="1.6"
                strokeLinecap="round"
            />
        </svg>
    );
}

export default function NavItem({
    label,
    path,
}: NavItemProps) {
    const normalizedLabel = label.toLowerCase();

    const isCinema = normalizedLabel.includes("cinema");
    const isAnime = normalizedLabel.includes("anime");

    return (
        <NavLink
            to={path}
            aria-label={label}
            title={label}
            data-tooltip={label}
            className={({ isActive }) =>
                `nav-item ${
                    isActive ? "nav-item--active" : ""
                }`
            }
        >
            <span className="nav-item__icon" aria-hidden="true">
                {isCinema && <CinemaInsignia />}
                {isAnime && <AnimeInsignia />}
            </span>

            {!isCinema && !isAnime && (
                <span className="nav-item__fallback">
                    {label}
                </span>
            )}
        </NavLink>
    );
}
