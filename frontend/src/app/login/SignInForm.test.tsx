import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SignInForm } from "./SignInForm";

vi.mock("../actions", () => ({ signIn: vi.fn() }));
afterEach(cleanup);

it("keeps the role dropdown on login only", () => {
  render(<SignInForm />);
  const select = screen.getByRole("combobox", { name: "Role" }) as HTMLSelectElement;
  const form = screen.getByRole("form") as HTMLFormElement;
  expect(new FormData(form).get("role")).toBe("commuter");
  fireEvent.change(select, { target: { value: "operator" } });
  expect(new FormData(form).get("role")).toBe("operator");
  fireEvent.click(screen.getByRole("button", { name: "Sign up" }));
  expect(screen.queryByRole("combobox", { name: "Role" })).toBeNull();
  expect(new FormData(screen.getByRole("form") as HTMLFormElement).has("role")).toBe(false);
  expect(screen.getByRole("heading", { name: "Commuter signup" })).toBeTruthy();
});
