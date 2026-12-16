import { useEffect, useMemo, useState } from "react";
import { RichText } from "./RichText";

export interface AnimatedReplyProps {
  text: string;
  animate?: boolean;
  asMarkdown?: boolean;
  wordsPerTick?: number;
  intervalMs?: number;
}

/**
 * Renders Ultron's replies with smooth word-by-word streaming animation
 * so responses flow naturally instead of appearing in a single sudden block.
 */
export function AnimatedReply({
  text,
  animate = true,
  asMarkdown = true,
  wordsPerTick = 2,
  intervalMs = 28,
}: AnimatedReplyProps) {
  const tokens = useMemo(() => (text ? text.split(/(\s+)/) : []), [text]);
  const [count, setCount] = useState(() => (animate ? Math.min(2, tokens.length) : tokens.length));

  useEffect(() => {
    if (!animate) {
      setCount(tokens.length);
      return;
    }
    setCount(Math.min(2, tokens.length));
    if (tokens.length <= 2) return;

    const timer = window.setInterval(() => {
      setCount((prev) => {
        const next = Math.min(tokens.length, prev + wordsPerTick);
        if (next >= tokens.length) window.clearInterval(timer);
        return next;
      });
    }, intervalMs);

    return () => window.clearInterval(timer);
  }, [animate, intervalMs, tokens, wordsPerTick]);

  const visible = count >= tokens.length ? text : tokens.slice(0, count).join("");
  const streaming = animate && count < tokens.length;

  if (asMarkdown) {
    return (
      <div className={streaming ? "reply-streaming" : undefined}>
        <RichText text={visible} />
      </div>
    );
  }

  return (
    <span className={streaming ? "reply-streaming" : undefined}>
      {visible}
      {streaming && <span className="reply-caret" aria-hidden="true">▍</span>}
    </span>
  );
}
