import { useAuth } from "./auth";

/** Plain-language wording for AI failure lines that are technical (token limits, schema validation). Customers get the plain
 *  sentence with the original behind a "Details" disclosure; platform admins keep the full text. Returns null for any other text. */
export function plainAiError(raw: string | null | undefined): string | null {
  const t = raw ?? "";
  if (/output-token limit|output_truncated/i.test(t)) return "The AI's answer was too long and was cut off.";
  if (/Invalid AI output|schema_invalid|malformed_json|List should have|String should have|Field required|validation errors? for/i.test(t))
    return "The AI's answer did not match the required format.";
  return null;
}

/** One AI failure line: raw text for platform admins; plain text plus a Details disclosure for customer workspaces. */
export function AiErrorText({ text, className }: { text: string; className?: string }) {
  const { me } = useAuth();
  const plain = me?.is_platform_admin || me?.workspace?.is_platform ? null : plainAiError(text);
  if (!plain) return <div className={className ?? "break-words text-fg"}>{text}</div>;
  return (
    <div className={className ?? "break-words text-fg"}>
      {plain}
      <details className="mt-0.5 text-2xs text-muted">
        <summary className="cursor-pointer select-none">Details</summary>
        <div className="mt-1 break-words font-mono">{text}</div>
      </details>
    </div>
  );
}
