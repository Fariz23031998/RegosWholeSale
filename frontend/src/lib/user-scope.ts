import type { RegosDefaultOption } from "@/types/settings";

export type UserFilterState = {
  allUsers: boolean;
  userIds: number[];
};

export function resolveScopedUserFilters(
  canReadAllUsers: boolean,
  defaultAttachedUser: RegosDefaultOption | null,
  filters: UserFilterState,
): UserFilterState {
  if (canReadAllUsers) {
    return filters;
  }
  if (defaultAttachedUser?.id) {
    return { allUsers: false, userIds: [defaultAttachedUser.id] };
  }
  return { allUsers: false, userIds: [] };
}

export function userFilterQueryParams(
  filters: UserFilterState,
): { all_users?: boolean; attached_user_ids?: number[] } {
  if (filters.allUsers) {
    return { all_users: true };
  }
  return {
    all_users: false,
    ...(filters.userIds.length > 0 ? { attached_user_ids: filters.userIds } : {}),
  };
}
