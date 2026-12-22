// MITRE ATT&CK techniques that TuxDeck can recognise from SSH log lines, with plain advice.
// The text is TuxDeck's own summary; the technique names and numbers come from https://attack.mitre.org.
// ATT&CK is a registered trademark of The MITRE Corporation. The labels are indicators, not proof.
const ATTACK = {
  "T1110.001": {
    name: "Password Guessing", tactic: "Credential Access", url: "https://attack.mitre.org/techniques/T1110/001/",
    what: "One address failed to log in 5 or more times, on only a few accounts: someone is trying passwords.",
    fix: ["Turn off SSH password logins and use keys only (PasswordAuthentication no).",
      "Block repeat offenders here, or let fail2ban do it automatically.",
      "If passwords must stay, add a second factor and a lockout policy."],
    mitigations: ["M1032 Multi-factor Authentication", "M1036 Account Use Policies", "M1027 Password Policies"],
  },
  "T1110.003": {
    name: "Password Spraying", tactic: "Credential Access", url: "https://attack.mitre.org/techniques/T1110/003/",
    what: "One address tried 5 or more different usernames, typical of bots working through common account names.",
    fix: ["Use keys only, so common usernames with weak passwords cannot work.",
      "Do not allow root or shared accounts over SSH.",
      "Block the address, and check that no account has an easy password."],
    mitigations: ["M1032 Multi-factor Authentication", "M1036 Account Use Policies", "M1018 User Account Management"],
  },
  "T1078": {
    name: "Valid Accounts", tactic: "Initial Access", url: "https://attack.mitre.org/techniques/T1078/",
    what: "A login worked from an address that had just failed many times. Treat it as a possible break-in until checked.",
    fix: ["Change that account's password and look for new keys in ~/.ssh/authorized_keys.",
      "Check who is logged in and what the account ran (last, history, the Logs page).",
      "End the session, block the address, and look for other accounts it touched."],
    mitigations: ["M1032 Multi-factor Authentication", "M1027 Password Policies", "M1026 Privileged Account Management"],
  },
};
