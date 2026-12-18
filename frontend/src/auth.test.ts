import { beforeEach, expect, it, vi } from "vitest";
const fake = vi.hoisted(() => ({
  user: {
    authenticateUser: vi.fn(),
    completeNewPasswordChallenge: vi.fn(),
    getSession: vi.fn(),
    signOut: vi.fn(),
    forgotPassword: vi.fn(),
    confirmPassword: vi.fn(),
  },
  current: true,
}));
vi.mock("amazon-cognito-identity-js", () => ({
  CognitoUserPool: class {
    getCurrentUser() {
      return fake.current ? fake.user : null;
    }
  },
  CognitoUser: class {
    constructor() {
      return fake.user;
    }
  },
  AuthenticationDetails: class {},
}));
import { Auth, SessionExpired } from "./auth";
const auth = () =>
  new Auth({ region: "eu-west-3", userPoolId: "pool", clientId: "client" });
beforeEach(() => {
  vi.resetAllMocks();
  fake.current = true;
});
it("handles rejected sign-in without exposing provider details", async () => {
  fake.user.authenticateUser.mockImplementation((_, callbacks) =>
    callbacks.onFailure(new Error("private")),
  );
  await expect(auth().login("user@example.invalid", "secret")).rejects.toThrow(
    "Sign-in failed. Check your email and password.",
  );
});
it("handles initial password replacement", async () => {
  const service = auth();
  fake.user.authenticateUser.mockImplementation((_, callbacks) =>
    callbacks.newPasswordRequired(),
  );
  expect(await service.login("user@example.invalid", "temporary")).toBe(
    "password",
  );
  fake.user.completeNewPasswordChallenge.mockImplementation(
    (_, __, callbacks) => callbacks.onSuccess(),
  );
  await service.replacePassword("Replacement123!");
  await expect(service.replacePassword("Replacement123!")).rejects.toThrow(
    "sign in again",
  );
});
it("restores and refreshes sessions through Cognito, rejecting expired sessions", async () => {
  const service = auth();
  fake.user.getSession.mockImplementation((callback) =>
    callback(null, {
      isValid: () => true,
      getIdToken: () => ({ getJwtToken: () => "token" }),
    }),
  );
  expect(await service.token()).toBe("token");
  fake.user.getSession.mockImplementation((callback) =>
    callback(new Error("expired"), null),
  );
  await expect(service.token()).rejects.toBeInstanceOf(SessionExpired);
  expect(fake.user.signOut).toHaveBeenCalled();
  fake.current = false;
  await expect(service.token()).rejects.toBeInstanceOf(SessionExpired);
});
it("supports password reset and logout", async () => {
  const service = auth();
  fake.user.forgotPassword.mockImplementation((callbacks) =>
    callbacks.inputVerificationCode(),
  );
  fake.user.confirmPassword.mockImplementation((_, __, callbacks) =>
    callbacks.onSuccess(),
  );
  await service.reset("user@example.invalid");
  await service.confirmReset(
    "user@example.invalid",
    "123456",
    "Replacement123!",
  );
  service.logout();
  expect(fake.user.signOut).toHaveBeenCalled();
});
