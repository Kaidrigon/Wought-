import "./Skeleton.css";

export type SkeletonVariant = "cinema" | "anime";

export type SkeletonProps = {
    shape?: "rect" | "text" | "circle";
    variant?: SkeletonVariant;
    width?: string | number;
    height?: string | number;
    className?: string;
};

export function Skeleton({
    shape = "rect",
    variant = "cinema",
    width,
    height,
    className = "",
}: SkeletonProps) {
    const classes = [
        "w-skeleton",
        shape === "text" ? "w-skeleton--text" : "",
        shape === "circle" ? "w-skeleton--circle" : "",
        variant === "anime" ? "w-skeleton--anime" : "",
        className,
    ]
        .filter(Boolean)
        .join(" ");

    return (
        <div
            className={classes}
            aria-hidden="true"
            style={{ width, height }}
        />
    );
}

export function HeroSkeleton({
    variant = "cinema",
    label,
}: {
    variant?: SkeletonVariant;
    label?: string;
}) {
    return (
        <div
            className={`w-hero-skeleton${variant === "anime" ? " w-hero-skeleton--anime" : ""}`}
            role="status"
            aria-live="polite"
            aria-label={label ?? "Loading featured content"}
        >
            <div className="w-hero-skeleton__content">
                {label && <span className="w-hero-skeleton__eyebrow">{label}</span>}
                <Skeleton variant={variant} width="72%" height="3.2rem" />
                <Skeleton variant={variant} shape="text" width="42%" />
                <Skeleton variant={variant} shape="text" width="96%" />
                <Skeleton variant={variant} shape="text" width="84%" />
                <div className="w-hero-skeleton__actions">
                    <Skeleton variant={variant} width="136px" height="44px" />
                    <Skeleton variant={variant} width="120px" height="44px" />
                </div>
            </div>
        </div>
    );
}

export function CardRowSkeleton({
    variant = "cinema",
    count = 6,
    showHeader = true,
}: {
    variant?: SkeletonVariant;
    count?: number;
    showHeader?: boolean;
}) {
    return (
        <div className="w-row-skeleton" aria-hidden="true">
            {showHeader && (
                <div className="w-row-skeleton__header">
                    <Skeleton variant={variant} width="190px" height="1.4rem" />
                </div>
            )}
            <div className="w-row-skeleton__grid">
                {Array.from({ length: count }).map((_, index) => (
                    <div className="w-row-skeleton__card" key={index}>
                        <Skeleton
                            variant={variant}
                            className="w-row-skeleton__poster"
                        />
                        <Skeleton variant={variant} shape="text" width="86%" />
                        <Skeleton variant={variant} shape="text" width="54%" />
                    </div>
                ))}
            </div>
        </div>
    );
}

export function DetailPageSkeleton({
    variant = "cinema",
    statusMessage,
}: {
    variant?: SkeletonVariant;
    statusMessage?: string;
}) {
    return (
        <div
            className="w-detail-skeleton"
            role="status"
            aria-live="polite"
            aria-label={statusMessage ?? "Loading title details"}
        >
            <div className="w-detail-skeleton__hero">
                <Skeleton
                    variant={variant}
                    className="w-detail-skeleton__poster"
                />
                <div className="w-detail-skeleton__info">
                    <Skeleton variant={variant} shape="text" width="32%" />
                    <Skeleton variant={variant} width="78%" height="2.75rem" />
                    <Skeleton variant={variant} shape="text" width="52%" />
                    <Skeleton variant={variant} shape="text" width="98%" />
                    <Skeleton variant={variant} shape="text" width="92%" />
                    <Skeleton variant={variant} shape="text" width="66%" />
                    {statusMessage && (
                        <p className="w-detail-skeleton__status">
                            {statusMessage}
                        </p>
                    )}
                </div>
            </div>
        </div>
    );
}
