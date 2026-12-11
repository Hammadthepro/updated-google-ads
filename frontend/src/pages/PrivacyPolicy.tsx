import { LegalDoc, LegalSection } from "./LegalDoc";

const sections: LegalSection[] = [
  {
    title: "Information we collect",
    content: [
      "Depending on how you use the Service, we may collect and process the following information.",
      "Account information: name, email address, authentication identifiers, and account-related records.",
      "Business information: business name, website URL, business description, location, industry, and anything else you submit for advertising research.",
      "Website content: when you give us a website address, the Service crawls publicly available pages of that site to understand the business and its offers.",
      "Campaign and performance information: advertising objectives, budgets, target locations, keywords, search terms, campaign structures, advertisements, performance metrics, and conversion information made available through accounts you connect.",
      "Integration information: OAuth access and refresh tokens, API keys, and configuration details needed to connect external services.",
      "Technical information: IP address, browser and device information, timestamps, application logs, and error records used for security and troubleshooting."
    ]
  },
  {
    title: "Google connections",
    content: [
      "If you connect a Google Ads account, you sign in with Google (OAuth) and choose what to allow. The Service then reads Google Ads information within the permissions you grant, such as account identifiers, campaigns, ad groups, advertisements, keywords, settings, and performance figures like impressions, clicks, costs, and conversions.",
      "You may also optionally connect Google Analytics 4 and Google Search Console. These are requested as read-only, and you can decline either one. The Service uses them to inform research, measurement, and reporting.",
      "The Service does not make a change to your Google Ads account until a person has reviewed and approved it inside the product.",
      "You can revoke the Service's access at any time in your Google Account security settings. Revoking access stops the features that depend on that data."
    ]
  },
  {
    title: "How we use information",
    content: [
      "We use information to operate the Service, authenticate users, connect the accounts you authorize, research businesses and advertising opportunities, draft campaign plans and recommendations, support monitoring and reporting, troubleshoot problems, maintain security, and respond to support requests.",
      "We do not sell personal information or Google user data."
    ]
  },
  {
    title: "Google API data and Limited Use",
    content: [
      "Auto Ads Pilot's use and transfer of information received from Google APIs adheres to the Google API Services User Data Policy, including its Limited Use requirements.",
      "Google user data is used only to provide or improve user-facing features that you request.",
      "We do not sell Google user data, use it for advertising or retargeting, or use it to train generalized artificial intelligence or machine-learning models.",
      "We do not transfer Google user data to third parties except as needed to provide a feature you requested, to comply with law, or to protect the Service and its users, and as Google's policies permit. The next section explains how data reaches our AI provider."
    ]
  },
  {
    title: "Artificial intelligence and external providers",
    content: [
      "The Service uses artificial intelligence to draft research, campaign plans, keywords, advertisements, and recommendations.",
      "To do this, the Service sends information to an AI provider. We use OpenRouter, which routes requests to the AI model configured for the workspace. What is sent depends on the feature, and may include business details, website content, keywords and search terms, campaign data and performance summaries, and your instructions.",
      "OpenRouter and the model providers behind it process that information under their own terms and privacy policies, and their retention practices may differ from ours.",
      "AI output may be inaccurate, incomplete, or unsuitable for your business. A person reviews and approves it before anything is applied to a Google Ads account."
    ]
  },
  {
    title: "Sharing of information",
    content: [
      "We share information with service providers that help us run the Service, such as hosting, database, email, and AI providers, only as needed for them to do so.",
      "Information is exchanged with Google when you authorize and use Google features.",
      "We may disclose information where required by law, in response to valid legal requests, to protect our rights or users, or to investigate security incidents.",
      "We do not sell personal information or Google user data."
    ]
  },
  {
    title: "Data storage and security",
    content: [
      "Account, business, campaign, and report data is stored in a PostgreSQL database.",
      "OAuth tokens and other integration credentials are encrypted at rest using application-level encryption.",
      "We use technical and organizational safeguards designed to protect information against unauthorized access, loss, misuse, alteration, or disclosure. No method of storage or transmission is completely secure, and we cannot guarantee absolute security."
    ]
  },
  {
    title: "Data retention and deletion",
    content: [
      "We keep information for as long as reasonably necessary to provide the Service, meet operational requirements, resolve disputes, enforce agreements, and comply with law. Retention can vary by type of information and by backups and provider practices.",
      "You can ask us to access, correct, or delete information associated with your account, subject to applicable law and legitimate retention needs.",
      "Disconnecting an integration stops future access through that authorization. It does not automatically delete data already stored in the Service or held by external providers."
    ]
  },
  {
    title: "Your choices and rights",
    content: [
      "Depending on where you live, you may have rights to access, correct, or delete your personal information, or to object to or restrict certain processing.",
      "You can disconnect integrations, revoke Google authorization, and stop using the Service at any time.",
      "To make a privacy request, contact us using the details below. We may need to verify your identity first."
    ]
  },
  {
    title: "Cookies and technical data",
    content: [
      "The Service uses cookies or similar technologies that are necessary for sign-in, session management, security, and basic functionality. You can manage cookies in your browser settings, but disabling them may stop the Service from working."
    ]
  },
  {
    title: "Children's privacy",
    content: [
      "The Service is not intended for children under 13, and we do not knowingly collect personal information from them."
    ]
  },
  {
    title: "International processing",
    content: [
      "Your information may be processed or stored in countries other than your own, depending on where our hosting and service providers operate. Those countries may have different data protection laws."
    ]
  },
  {
    title: "Changes to this policy",
    content: [
      "We may update this Privacy Policy from time to time. Changes are published on this page with a new \"Last updated\" date. Where required by law, we will give notice of material changes."
    ]
  }
];

export default function PrivacyPolicy() {
  return (
    <LegalDoc
      title="Privacy Policy"
      intro={'This Privacy Policy explains how Auto Ads Pilot ("we", "us", or "our") collects, uses, stores, and shares information when you use our website, application, and related services (the "Service").'}
      sections={sections}
      contactTitle="Contact us"
      contactIntro="For questions or requests about this Privacy Policy or your personal information, contact:"
    />
  );
}
