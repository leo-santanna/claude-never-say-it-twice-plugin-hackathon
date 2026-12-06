import type { User } from "../generated/graphql";

export function accounts(u: User): string {
  return u.id;
}
