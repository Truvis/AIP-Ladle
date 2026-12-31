/** Settings, Site and AI, Email: how this site sends mail. See app/mail.py. */
import { api, state } from '../api.js'
import { fill, h } from '../dom.js'
import { field, guard, segmented, select, toast } from '../widgets.js'
import { section } from './settings.js'

/** Mail services that need no looking up: [name, server, port, security, what to know]. */
const SERVICES = {
  gmail: [
    'Gmail',
    'smtp.gmail.com',
    587,
    'starttls',
    'Needs an app password, which you make in your Google account, under Security, once two-step verification is on.',
  ],
  workspace: [
    'Google Workspace, relay',
    'smtp-relay.gmail.com',
    587,
    'starttls',
    'An admin switches the SMTP relay service on in the Google Admin console. With this server’s address allowed there, no password is needed.',
  ],
  relay: [
    'Microsoft 365, relay without a password',
    '',
    25,
    'starttls',
    'The server is the MX name of your domain, such as example-com.mail.protection.outlook.com. An admin adds a connector for this server’s public address in the Exchange admin center. Leave the user name and password empty.',
  ],
  exchange: [
    'Your own Exchange server',
    '',
    587,
    'starttls',
    'The name on its certificate has to be the one you fill in here, and the certificate has to be one that is trusted everywhere.',
  ],
  icloud: ['iCloud', 'smtp.mail.me.com', 587, 'starttls', 'Needs an app-specific password from your Apple account.'],
  yahoo: ['Yahoo', 'smtp.mail.yahoo.com', 465, 'ssl', 'Needs an app password from your Yahoo account.'],
  fastmail: ['Fastmail', 'smtp.fastmail.com', 465, 'ssl', 'Needs an app password from Settings, Privacy & Security.'],
  zoho: ['Zoho', 'smtp.zoho.com', 465, 'ssl', 'Accounts in Europe use smtp.zoho.eu.'],
  ses: [
    'Amazon SES',
    'email-smtp.us-east-1.amazonaws.com',
    587,
    'starttls',
    'Change us-east-1 to your region. The user name and password are SMTP credentials made in SES, not your AWS keys.',
  ],
  sendgrid: [
    'SendGrid',
    'smtp.sendgrid.net',
    587,
    'starttls',
    'The user name is the word apikey, and the password an API key.',
  ],
  mailgun: ['Mailgun', 'smtp.mailgun.org', 587, 'starttls', 'Domains in Europe use smtp.eu.mailgun.org.'],
  brevo: ['Brevo', 'smtp-relay.brevo.com', 587, 'starttls', 'Use the SMTP key from Brevo as the password.'],
}

/** What an admin does once at Microsoft, so that this site may send. */
const microsoftSteps = () =>
  h(
    'details',
    h('summary', 'How to set this up in Microsoft Entra'),
    h(
      'ol.numbered',
      h('li', 'Open entra.microsoft.com as an admin, and go to App registrations, New registration. Any name will do.'),
      h('li', 'Copy the Directory (tenant) ID and the Application (client) ID from its Overview.'),
      h(
        'li',
        'Under API permissions, choose Add a permission, Microsoft Graph, Application permissions, Mail.Send. Then press Grant admin consent.',
      ),
      h('li', 'Under Certificates & secrets, make a client secret and copy its Value. It is shown only once.'),
      h('li', 'Fill in the three here, and the address of a mailbox to send from. A shared mailbox needs no license.'),
    ),
    h(
      'p.help',
      'By itself, Mail.Send lets the app send from every mailbox of the organization. To limit it to one, an Exchange admin uses “RBAC for Applications” with the role “Application Mail.Send” instead of the permission in step 3.',
    ),
  )

/**
 * The section with everything about mail.
 * @param {object} settings As /api/settings has them.
 * @param {string[]} locked Names of the ones that are set in the environment.
 * @param {(values: object) => void} save
 */
export function mailSection(settings, locked, save) {
  const text = (name, attributes = {}) =>
    h('input', { value: settings[name], disabled: locked.includes(name), autocapitalize: 'none', ...attributes })
  const secret = (name) =>
    h('input', {
      type: 'password',
      autocomplete: 'new-password',
      placeholder: settings[`${name}_set`] ? 'Saved. Type to replace it.' : '',
      disabled: locked.includes(name),
    })
  let method = settings.mail_method
  const host = text('smtp_host', { placeholder: 'smtp.example.com' })
  const port = text('smtp_port', { inputmode: 'numeric' })
  const user = text('smtp_user', { autocomplete: 'off' })
  const password = secret('smtp_password')
  const tenant = text('ms_tenant', { placeholder: 'example.com', autocomplete: 'off' })
  const client = text('ms_client_id', { placeholder: '1a2b3c4d-…', autocomplete: 'off' })
  const clientSecret = secret('ms_client_secret')
  const from = text('mail_from', { placeholder: 'recipes@example.com' })
  const siteUrl = text('site_url', { placeholder: location.origin })
  const PORTS = { starttls: 587, ssl: 465, none: 25 }
  const security = select(
    [
      ['starttls', 'STARTTLS (usually port 587)'],
      ['ssl', 'SSL/TLS (usually port 465)'],
      ['none', 'None (only inside your own network)'],
    ],
    settings.smtp_security,
    (value) => {
      // The usual port goes along, unless somebody chose another one
      if (['587', '465', '25'].includes(port.value)) port.value = PORTS[value]
    },
    { disabled: locked.includes('smtp_security') },
  )

  const about = h('p.help')
  const known = Object.keys(SERVICES).find((name) => SERVICES[name][1] && SERVICES[name][1] === settings.smtp_host)
  const tell = (name) => {
    about.textContent = SERVICES[name]?.[4] || ''
    about.hidden = !about.textContent
  }
  const service = select(
    [['', 'Another one'], ...Object.entries(SERVICES).map(([name, [label]]) => [name, label])],
    known || '',
    (name) => {
      tell(name)
      if (!name) return
      const [, server, usualPort, usualSecurity] = SERVICES[name]
      if (!host.disabled) host.value = server
      if (!port.disabled) port.value = usualPort
      if (!security.disabled) security.value = usualSecurity
    },
  )
  tell(known)

  const values = () => ({
    mail_method: method,
    smtp_host: host.value.trim(),
    smtp_port: port.value.trim(),
    smtp_security: security.value,
    smtp_user: user.value.trim(),
    ms_tenant: tenant.value.trim(),
    ms_client_id: client.value.trim(),
    mail_from: from.value.trim(),
    ...(password.value && { smtp_password: password.value }), // left out when empty, so saving doesn't erase them
    ...(clientSecret.value && { ms_client_secret: clientSecret.value.trim() }),
  })
  const to = h('input', { type: 'email', value: state.user.email, placeholder: 'you@example.com' })
  const test = guard(async (event) => {
    const button = event.currentTarget
    button.disabled = true
    try {
      const answer = await api('/api/settings/mail-test', 'POST', { ...values(), to: to.value })
      toast(`Sent. Look in the mailbox of ${answer.to}.`)
    } finally {
      button.disabled = false
    }
  })

  const form = h('div.stack')
  const draw = () =>
    fill(
      form,
      method === 'microsoft'
        ? [
            h(
              'p.note',
              'For Exchange Online in Microsoft 365. This site signs in as an app, so it needs nobody’s password, and SMTP can stay switched off.',
            ),
            microsoftSteps(),
            h('div.fields', field('Directory (tenant) ID', tenant), field('Application (client) ID', client)),
            field(
              'Client secret',
              clientSecret,
              'Its Value, not its Secret ID. It expires; make a new one before that.',
            ),
          ]
        : [
            field('Service', service),
            about,
            h('div.fields', field('Mail server', host), field('Port', port)),
            field('Security', security),
            h(
              'div.fields',
              field('User name', user, 'Often your whole email address. Empty if the server needs none.'),
              field('Password', password, 'Many services need an app password, which you make in your account there.'),
            ),
          ],
    )
  draw()

  return section(
    'Email',
    'For mailing recipes and shopping lists, invitations, and new passwords.',
    h('span', { id: 'mail' }),
    locked.some((name) => /^(smtp|mail|ms_|site_url)/.test(name)) &&
      h('p.note', 'Some of these are set in the server’s environment and can only be changed there.'),
    !locked.includes('mail_method') &&
      h(
        'div.field',
        h('span.label', 'How mail is sent'),
        segmented(
          [
            ['smtp', 'Mail server (SMTP)'],
            ['microsoft', 'Microsoft 365 or Exchange Online'],
          ],
          method,
          (value) => ((method = value), draw()),
          'How mail is sent',
        ),
      ),
    form,
    field('Mail comes from', from),
    field(
      'Address of this site',
      siteUrl,
      'For the links in mail. Without it, people can’t ask for a new password themselves, and household managers can’t mail invitations.',
    ),
    h(
      'div.row.end',
      h('div.grow', field('Send a test to', to)),
      h('button.btn', { type: 'button', onclick: test }, 'Send a test'),
    ),
    h(
      'div',
      h(
        'button.btn.main',
        { type: 'button', onclick: () => save({ ...values(), site_url: siteUrl.value.trim() }) },
        'Save email settings',
      ),
    ),
  )
}
