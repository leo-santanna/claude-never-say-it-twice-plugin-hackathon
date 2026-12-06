import type { User } from "../generated/graphql";

export function audit(u: User): string {
  return u.id;
}
