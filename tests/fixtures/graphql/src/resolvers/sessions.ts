import type { User } from "../generated/graphql";

export function sessions(u: User): string {
  return u.id;
}
