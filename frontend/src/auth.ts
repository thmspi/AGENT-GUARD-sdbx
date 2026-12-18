import {
  AuthenticationDetails,
  CognitoUser,
  CognitoUserPool,
  type CognitoUserSession,
} from "amazon-cognito-identity-js";
export type Config = { region: string; userPoolId: string; clientId: string };
export class SessionExpired extends Error {}
export class Auth {
  private pool: CognitoUserPool;
  private pending?: CognitoUser;
  constructor(config: Config) {
    this.pool = new CognitoUserPool({
      UserPoolId: config.userPoolId,
      ClientId: config.clientId,
      Storage: sessionStorage,
    });
  }
  login(email: string, password: string): Promise<"ready" | "password"> {
    const user = new CognitoUser({
      Username: email,
      Pool: this.pool,
      Storage: sessionStorage,
    });
    return new Promise((resolve, reject) =>
      user.authenticateUser(
        new AuthenticationDetails({ Username: email, Password: password }),
        {
          onSuccess: () => {
            this.pending = undefined;
            resolve("ready");
          },
          onFailure: () =>
            reject(new Error("Sign-in failed. Check your email and password.")),
          newPasswordRequired: () => {
            this.pending = user;
            resolve("password");
          },
        },
      ),
    );
  }
  replacePassword(password: string): Promise<void> {
    const user = this.pending;
    if (!user) return Promise.reject(new Error("Please sign in again."));
    return new Promise((resolve, reject) =>
      user.completeNewPasswordChallenge(
        password,
        {},
        {
          onSuccess: () => {
            this.pending = undefined;
            resolve();
          },
          onFailure: () =>
            reject(
              new Error(
                "Password could not be changed. Use at least 12 characters with upper and lowercase letters, a number, and a symbol.",
              ),
            ),
        },
      ),
    );
  }
  async token(): Promise<string> {
    const user = this.pool.getCurrentUser();
    if (!user) throw new SessionExpired();
    return new Promise((resolve, reject) =>
      user.getSession(
        (error: Error | null, session: CognitoUserSession | null) => {
          if (error || !session?.isValid()) {
            user.signOut();
            reject(new SessionExpired());
          } else resolve(session.getIdToken().getJwtToken());
        },
      ),
    );
  }
  reset(email: string): Promise<void> {
    const user = new CognitoUser({
      Username: email,
      Pool: this.pool,
      Storage: sessionStorage,
    });
    return new Promise((resolve, reject) =>
      user.forgotPassword({
        onSuccess: () => resolve(),
        inputVerificationCode: () => resolve(),
        onFailure: () =>
          reject(
            new Error(
              "Reset could not be started. Try again or contact your administrator.",
            ),
          ),
      }),
    );
  }
  confirmReset(email: string, code: string, password: string): Promise<void> {
    const user = new CognitoUser({
      Username: email,
      Pool: this.pool,
      Storage: sessionStorage,
    });
    return new Promise((resolve, reject) =>
      user.confirmPassword(code, password, {
        onSuccess: () => resolve(),
        onFailure: () =>
          reject(
            new Error(
              "Reset failed. Check the code and password requirements.",
            ),
          ),
      }),
    );
  }
  logout() {
    this.pending = undefined;
    this.pool.getCurrentUser()?.signOut();
  }
}
