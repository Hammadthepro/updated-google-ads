// Transactional email for sign-up verification and password reset. Real SMTP only: when no mail server is configured the send
// FAILS (and the user sees an error) instead of pretending the email went out.
import nodemailer, { type Transporter } from "nodemailer";
import type { MailConfig } from "./config.js";

export type Mail = { to: string; subject: string; text: string; html: string };

const escape = (s: string) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

/** The logo mark as a PNG (mail clients block SVG), served by the frontend at the same origin as the action link. */
const markUrl = (actionUrl: string) => `${new URL(actionUrl).origin}/brand/countersign-mark.png`;

/** One layout for every email: a heading, a sentence, a button and the plain link. */
export function render(opts: { heading: string; body: string; action: string; url: string; footer: string }): Pick<Mail, "text" | "html"> {
  const text = `${opts.heading}\n\n${opts.body}\n\n${opts.action}: ${opts.url}\n\n${opts.footer}\n`;
  // Auto Ads Pilot email: docket paper, a sheet, notary-ink text and an ink primary button (docs/brand). Web fonts are not
  // reliable in mail clients, so the brand faces fall back to system sans / mono.
  const html = `<!doctype html><html><body style="margin:0;font-family:'IBM Plex Sans',Arial,sans-serif;background:#f5f7f9;padding:32px 16px;color:#131b28">
<div style="max-width:520px;margin:auto">
<p style="margin:0 0 16px;font-family:'Bricolage Grotesque',Arial,sans-serif;font-weight:700;font-size:20px;letter-spacing:-0.03em;color:#0e1624">
<img src="${escape(markUrl(opts.url))}" width="24" height="24" alt="" style="display:inline-block;border:0;border-radius:6px;vertical-align:-5px;margin-right:8px">countersign</p>
<div style="background:#fcfdff;border:1px solid #dbdee3;border-radius:12px;padding:28px">
<h1 style="font-family:'Bricolage Grotesque',Arial,sans-serif;font-size:24px;letter-spacing:-0.02em;margin:0 0 12px;color:#131b28">${escape(opts.heading)}</h1>
<p style="font-size:14px;line-height:1.55;margin:0 0 20px">${escape(opts.body)}</p>
<p style="margin:0 0 20px"><a href="${escape(opts.url)}" style="display:inline-block;background:#0e1624;color:#f5f7f9;padding:12px 18px;border-radius:8px;text-decoration:none;font-size:14px;font-weight:500">${escape(opts.action)}</a></p>
<p style="font-family:'IBM Plex Mono',Menlo,monospace;font-size:11.5px;color:#5c6470;word-break:break-all;margin:0 0 12px">${escape(opts.url)}</p>
<p style="font-size:12px;color:#5c6470;margin:0">${escape(opts.footer)}</p></div>
<p style="font-family:'IBM Plex Mono',Menlo,monospace;font-size:11px;letter-spacing:0.06em;text-transform:uppercase;color:#5c6470;margin:16px 0 0">Auto Ads Pilot · Nothing goes live unsigned.</p>
</div></body></html>`;
  return { text, html };
}

export function verificationMail(to: string, url: string): Mail {
  return { to, subject: "Verify your email address · Auto Ads Pilot", ...render({
    heading: "Confirm your email", body: "Confirm this address to finish creating your Auto Ads Pilot account.",
    action: "Verify email", url, footer: "If you did not sign up, ignore this email. The link expires in 24 hours." }) };
}

export function resetMail(to: string, url: string): Mail {
  return { to, subject: "Reset your password · Auto Ads Pilot", ...render({
    heading: "Reset your password", body: "Someone asked to reset the password for this account. Use the button to choose a new one.",
    action: "Choose a new password", url, footer: "If this was not you, ignore this email: your password stays the same. The link expires in 1 hour." }) };
}

export class Mailer {
  private transport: Transporter | null;
  constructor(private readonly config: MailConfig) {
    this.transport = config
      ? nodemailer.createTransport({ host: config.host, port: config.port, secure: config.secure,
          auth: config.user ? { user: config.user, pass: config.password } : undefined })
      : null;
  }

  get configured(): boolean {
    return this.transport !== null;
  }

  async send(mail: Mail): Promise<void> {
    if (!this.transport || !this.config) {
      throw new Error("Email is not configured (SMTP_HOST): verification and password-reset emails cannot be sent");
    }
    await this.transport.sendMail({ from: this.config.from, ...mail });
  }
}
