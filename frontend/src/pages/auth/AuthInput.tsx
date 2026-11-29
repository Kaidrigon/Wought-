
import type { ReactNode } from "react";

interface AuthInputProps {
    label: string;
    name: string;
    type?: string;
    value: string;
    placeholder: string;
    autoComplete?: string;
    required?: boolean;
    maxLength?: number;
    onChange: (value: string) => void;
    rightSlot?: ReactNode;
}

export default function AuthInput({
    label,
    name,
    type = "text",
    value,
    placeholder,
    autoComplete,
    required = true,
    maxLength,
    onChange,
    rightSlot,
}: AuthInputProps) {
    return (
        <div className="auth-field">
            <label
                className="auth-field__label"
                htmlFor={name}
            >
                {label}
            </label>

            <div className="auth-field__control">
                <input
                    id={name}
                    name={name}
                    type={type}
                    value={value}
                    placeholder={placeholder}
                    autoComplete={autoComplete}
                    required={required}
                    maxLength={maxLength}
                    onChange={(event) =>
                        onChange(event.target.value)
                    }
                />

                {rightSlot && (
                    <div className="auth-field__action">
                        {rightSlot}
                    </div>
                )}
            </div>
        </div>
    );
}
