import type { User } from "../generated/graphql";

export function search(u: User): string {
  return u.id;
}
