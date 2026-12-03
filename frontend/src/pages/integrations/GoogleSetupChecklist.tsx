import { Notice } from "../../components/ui";

/** One-time Google Cloud setup. One Web OAuth client powers Google sign-in and the Ads / Analytics / Search Console connections. */
export function GoogleSetupChecklist({ integrationsRedirectUri }: { integrationsRedirectUri: string }) {
  const signIn = `${window.location.origin}/api/auth/callback/google`;
  const code = (t: string) => <code className="break-all font-mono text-xs">{t}</code>;
  return (
    <Notice tone="run">
      <b>One-time Google setup (one OAuth client for sign-in and for Google connections).</b>
      <ol className="mt-1 list-decimal space-y-1 pl-5">
        <li>Enable the <b>Google Ads API</b>, the <b>Google Analytics Admin API</b> and <b>Analytics Data API</b>, and the <b>Search Console API</b>.</li>
        <li>OAuth consent screen: add the scopes {code("adwords")}, {code("analytics.readonly")}, {code("webmasters.readonly")}, plus openid, email and profile.</li>
        <li>Create one <b>Web</b> OAuth client and list BOTH authorized redirect URIs:
          <ul className="mt-1 list-disc pl-5">
            <li>Sign-in: {code(signIn)}</li>
            <li>Google connections: {code(integrationsRedirectUri)}</li>
          </ul></li>
        <li>Enter its client ID and secret once, in the Google Ads card below.</li>
        <li>Until Google verifies the app, only the test users listed on the consent screen can sign in.</li>
      </ol>
    </Notice>
  );
}
