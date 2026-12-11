import { LegalDoc, LegalSection } from "./LegalDoc";

const sections: LegalSection[] = [
  {
    title: "Acceptance of terms",
    content: [
      "By accessing or using Auto Ads Pilot (the \"Service\"), you agree to these Terms of Service (\"Terms\"). If you do not agree, do not use the Service.",
      "You represent that you have the legal authority to accept these Terms for yourself or for the business or organization you represent."
    ]
  },
  {
    title: "Description of the Service",
    content: [
      "Auto Ads Pilot is an AI-assisted platform for Google Ads research, campaign planning, keyword research, advertising content drafting, monitoring, and reporting. Its core rule is that nothing goes live unsigned: the Service drafts changes, and a person approves them before they are made in a Google Ads account.",
      "Features and integrations may change, be added, suspended, or discontinued as the Service develops.",
      "The Service does not guarantee advertising approval, campaign performance, leads, sales, conversions, revenue, or any return on advertising spend."
    ]
  },
  {
    title: "Account and access",
    content: [
      "You are responsible for keeping your account credentials confidential and for activity under your account.",
      "You must provide accurate information and keep it up to date.",
      "Tell us promptly if you suspect unauthorized access to your account.",
      "You must not share access in a way that violates these Terms or applicable law."
    ]
  },
  {
    title: "Google authorization",
    content: [
      "Some features require you to connect a Google Ads account, and optionally Google Analytics 4 and Google Search Console, through Google's authorization process.",
      "You are responsible for choosing the correct account, reviewing the permissions requested, and having the authority to grant access.",
      "Your use of Google products remains subject to Google's terms, policies, and advertising requirements.",
      "You can revoke the Service's access in your Google Account. Features that depend on that access will stop working."
    ]
  },
  {
    title: "AI-generated content and recommendations",
    content: [
      "The Service uses artificial intelligence, through a third-party AI provider, to generate keywords, campaign structures, advertisements, budget suggestions, targeting recommendations, research summaries, and other output.",
      "AI output may be inaccurate, incomplete, outdated, or unsuitable. It is decision-support material, not a guarantee of results.",
      "You must review and verify settings, keywords, advertisements, targeting, budgets, landing pages, and other output before approving it.",
      "You remain responsible for deciding whether to approve, modify, or discontinue any campaign or recommendation."
    ]
  },
  {
    title: "Approval and advertising activity",
    content: [
      "The Service is designed so that changes to your Google Ads account are made only after a person approves them. By approving a change you authorize the Service to apply it through your connected account.",
      "You are responsible for the advertising activity in your Google Ads account, including budgets, bids, targeting, advertisements, landing pages, and settings.",
      "You must monitor your accounts and spending yourself. The Service may not detect every error, policy issue, performance change, or unexpected charge.",
      "Google may review, restrict, reject, suspend, or change advertising accounts and campaigns under its own policies. We do not control Google's decisions."
    ]
  },
  {
    title: "Your responsibilities and prohibited use",
    content: [
      "You agree to use the Service lawfully and in line with these Terms and applicable third-party policies.",
      "You must not use the Service to create or distribute unlawful, misleading, fraudulent, infringing, or harmful content.",
      "You must not attempt unauthorized access, interfere with the Service, introduce malicious code, reverse engineer restricted components, or abuse integrations or infrastructure.",
      "You must not use the Service in a way that violates Google's terms, advertising policies, or API policies, or the rights of any person or organization."
    ]
  },
  {
    title: "Third-party services",
    content: [
      "The Service integrates with Google and other providers, including AI (OpenRouter), hosting, and data services.",
      "Third-party services are run independently and may have their own terms, privacy policies, availability, and charges.",
      "We are not responsible for the operation, decisions, policies, or availability of third-party services."
    ]
  },
  {
    title: "Fees and payments",
    content: [
      "If paid plans are offered, prices, billing periods, usage limits, and payment terms are shown before you buy.",
      "You are responsible for subscription charges and for any separate fees charged by Google or other third parties, including your Google Ads spend.",
      "Unless stated otherwise or required by law, fees already paid are non-refundable."
    ]
  },
  {
    title: "Intellectual property",
    content: [
      "The Service, including its software, design, and branding, is owned by or licensed to the Service operator and protected by intellectual property law.",
      "You keep your rights in the information and materials you provide, and you give us the permissions needed to operate the Service for you.",
      "You are responsible for making sure materials you submit or use in advertisements do not infringe anyone else's rights.",
      "Subject to applicable law and third-party terms, you may use output generated for your account in your business."
    ]
  },
  {
    title: "Availability and changes",
    content: [
      "We aim to keep the Service available but do not guarantee uninterrupted or error-free operation.",
      "Features may be updated, suspended, or discontinued for maintenance, security, technical, or business reasons.",
      "We may restrict access where reasonably necessary to protect the Service, users, or third parties."
    ]
  },
  {
    title: "Disclaimer of warranties",
    content: [
      "To the maximum extent permitted by law, the Service is provided \"as is\" and \"as available\".",
      "We disclaim warranties not expressly stated in these Terms, including implied warranties of merchantability, fitness for a particular purpose, and non-infringement, to the extent the law allows.",
      "We do not warrant that AI output will be accurate, that campaigns will be approved, or that the Service will achieve a particular advertising or business result."
    ]
  },
  {
    title: "Limitation of liability",
    content: [
      "To the maximum extent permitted by law, the Service operator is not liable for indirect, incidental, special, consequential, exemplary, or punitive damages, or for loss of profits, revenue, or data, or business interruption, arising from your use of the Service.",
      "We are not responsible for advertising spend, campaign performance, Google account suspensions, rejected advertisements, third-party outages, or decisions made using AI-generated recommendations.",
      "Nothing in these Terms excludes or limits liability that cannot legally be excluded or limited."
    ]
  },
  {
    title: "Suspension and termination",
    content: [
      "You may stop using the Service at any time and disconnect the integrations you authorized.",
      "We may suspend or terminate access if you materially violate these Terms, create a security risk, misuse the Service, or where needed to comply with law.",
      "Termination does not automatically delete information already stored or retained as described in our Privacy Policy or held by third-party providers."
    ]
  },
  {
    title: "Changes to these Terms",
    content: [
      "We may revise these Terms from time to time. Updated Terms are published on this page with a new \"Last updated\" date.",
      "Where required by law, we will give notice of material changes. Continuing to use the Service after updated Terms take effect means you accept them, where the law allows."
    ]
  },
  {
    title: "Governing law",
    content: [
      "These Terms are governed by applicable law. [Governing law and dispute resolution: to be completed by the Service operator.]",
      "Nothing in these Terms removes rights you have under mandatory consumer protection laws."
    ]
  }
];

export default function TermsOfService() {
  return (
    <LegalDoc
      title="Terms of Service"
      intro={'These Terms of Service ("Terms") govern your access to and use of Auto Ads Pilot, including its website, application, and related services (the "Service").'}
      sections={sections}
      contactTitle="Contact"
      contactIntro="If you have questions about these Terms, contact:"
    />
  );
}
