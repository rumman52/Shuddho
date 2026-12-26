/** Never render a provider response, which can contain identifiers or link material. */
export function authFailureCode(failure: unknown): string {
  return typeof failure === "object" && failure && "code" in failure && typeof failure.code === "string"
    ? failure.code : "";
}

export function authFailureMessage(failure: unknown): string {
  switch (authFailureCode(failure)) {
    case "invalid_credentials":
    case "user_not_found":
      return "The email or password is incorrect. Check both and try again.";
    case "email_not_confirmed":
      return "Confirm your email before signing in. You can request another confirmation below.";
    case "over_email_send_rate_limit":
    case "over_request_rate_limit":
      return "Too many requests. Please try again later.";
    case "weak_password":
    case "same_password":
      return "Choose a different, stronger password and try again.";
    case "email_address_invalid":
      return "Check your email address and try again.";
    case "otp_expired":
    case "session_not_found":
    case "refresh_token_not_found":
      return "This account link or session has expired. Request a new link.";
    default:
      return "Account access could not finish. Check your connection and try again.";
  }
}
