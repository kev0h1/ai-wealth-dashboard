export function additionalPublicPages({ paths, facts }) {
  const security = {
    title: 'Sorted security and privacy',
    description: 'How Sorted keeps bank access in your control and protects the data you choose to share.',
    body: `<section class="section wrap content-page">
        <div class="content-intro">
          <h1>Security that stays in your control</h1>
          <p>Sorted helps you understand the money in your everyday accounts. You choose what to connect and can change your mind in the app at any time.</p>
        </div>
        <div class="content-grid">
          <section>
            <h2>Read-only access</h2>
            <p>Sorted shows the accounts you choose through Finexer LTD’s regulated account information service. You make any payments and transfers in your bank app.</p>
          </section>
          <section>
            <h2>Your bank and your consent</h2>
            <p>You authenticate directly with your bank when you connect an account. Sorted does not see or store your online banking credentials. Your consent is time-limited and Sorted shows when it needs renewing.</p>
            <p>You can withdraw consent in the app by disconnecting an account or through your bank. Disconnecting removes the accounts and transactions from that connection and revokes the underlying consent.</p>
          </section>
          <section>
            <h2>Safeguarding your data</h2>
            <p>Bank access tokens are encrypted at rest. Data is encrypted in transit. Access is controlled and limited to operating the service, with encrypted nightly backups.</p>
          </section>
          <section>
            <h2>Manage your information</h2>
            <p>You can delete your account in the app. Your records are erased across our systems, subject to the retention periods set out in our privacy policy.</p>
            <p><a class="text-link" href="${paths.privacy}">Read the privacy policy</a></p>
          </section>
        </div>
      </section>`,
  };

  const about = {
    title: 'About Sorted',
    description: 'Sorted is an app for clearer everyday money decisions in the UK.',
    body: `<section class="section wrap content-page">
        <div class="content-intro">
          <h1>Clearer everyday money</h1>
          <p>Sorted is an app for people in the UK who want a clearer view of what they have, what is due and what may be left before payday.</p>
        </div>
        <div class="content-grid">
          <section>
            <h2>A useful view of everyday money</h2>
            <p>Connect the accounts you choose to see spending, upcoming payments and an estimated Left to spend in one place. Your bank remains the place where you make payments and transfers.</p>
          </section>
          <section>
            <h2>Who makes Sorted</h2>
            <p>Sorted is a trading name of ${facts.company.name}, a company registered in England and Wales under company number ${facts.company.number}.</p>
            <p><a class="text-link" href="${facts.company.source}">View the Companies House record</a></p>
          </section>
          <section>
            <h2>Get in touch</h2>
            <p>For questions about Sorted, email <a class="text-link" href="mailto:info@auriqltd.co.uk">info@auriqltd.co.uk</a>.</p>
          </section>
          <section>
            <h2>Know the details</h2>
            <p>Our <a class="text-link" href="${paths.privacy}">privacy policy</a> explains how we handle personal data. Our <a class="text-link" href="${paths.terms}">terms and conditions</a> explain how the service works.</p>
          </section>
        </div>
      </section>`,
  };

  return { security, about };
}
