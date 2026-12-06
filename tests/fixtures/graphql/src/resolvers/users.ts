import type { User } from "../generated/graphql";

export function users(u: User): string {
  return u.id;
}
