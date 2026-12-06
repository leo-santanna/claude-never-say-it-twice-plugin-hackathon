import type { User } from "../generated/graphql";

export function billing(u: User): string {
  return u.id;
}
