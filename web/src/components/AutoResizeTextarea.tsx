import { useLayoutEffect, useRef, type TextareaHTMLAttributes } from "react";

export interface AutoResizeTextareaProps
  extends Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, "rows"> {
  minRows?: number;
  /** When true, pressing Enter without Shift blurs or triggers onEnter instead of inserting a newline. */
  preventNewlineOnEnter?: boolean;
  onEnterPress?: () => void;
}

export function AutoResizeTextarea({
  minRows = 1,
  preventNewlineOnEnter = false,
  onEnterPress,
  value,
  onKeyDown,
  className = "",
  style,
  ...rest
}: AutoResizeTextareaProps) {
  const ref = useRef<HTMLTextAreaElement | null>(null);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight}px`;
  }, [value]);

  return (
    <textarea
      ref={ref}
      rows={minRows}
      value={value}
      onKeyDown={(e) => {
        if (preventNewlineOnEnter && e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          onEnterPress?.();
        }
        onKeyDown?.(e);
      }}
      className={`resize-none overflow-hidden ${className}`}
      style={style}
      {...rest}
    />
  );
}
