import { useCallback, useEffect, useMemo, useState } from "react";
import { usePermissions } from "@/hooks/use-permissions";
import {
  resolveScopedUserFilters,
  userFilterQueryParams,
  type UserFilterState,
} from "@/lib/user-scope";
import { fetchMyRegosDefaults } from "@/lib/settings-api";
import { useAuth } from "@/store/auth";
import type { RegosDefaultOption } from "@/types/settings";

export function useUserScope() {
  const token = useAuth((s) => s.accessToken);
  const { canReadAllDashboardUsers, canAccessDashboard } = usePermissions();
  const canReadAll = canReadAllDashboardUsers();
  const canAccess = canAccessDashboard();
  const [defaultAttachedUser, setDefaultAttachedUser] = useState<RegosDefaultOption | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    if (!token) {
      setDefaultAttachedUser(null);
      setReady(false);
      return;
    }

    let cancelled = false;
    setReady(false);
    void fetchMyRegosDefaults(token)
      .then((response) => {
        if (cancelled) return;
        setDefaultAttachedUser(response.defaults.attached_user ?? null);
      })
      .catch(() => {
        if (!cancelled) setDefaultAttachedUser(null);
      })
      .finally(() => {
        if (!cancelled) setReady(true);
      });

    return () => {
      cancelled = true;
    };
  }, [token]);

  const scopedUserFilters = useCallback(
    (filters: UserFilterState): UserFilterState =>
      resolveScopedUserFilters(canReadAll, defaultAttachedUser, filters),
    [canReadAll, defaultAttachedUser],
  );

  const scopedUserQueryParams = useCallback(
    (filters: UserFilterState) => userFilterQueryParams(scopedUserFilters(filters)),
    [scopedUserFilters],
  );

  const usersForLabel = useMemo(() => {
    if (canReadAll || !defaultAttachedUser) return [];
    return [defaultAttachedUser];
  }, [canReadAll, defaultAttachedUser]);

  return {
    canAccessDashboard: canAccess,
    canReadAllUsers: canReadAll,
    defaultAttachedUser,
    ready,
    scopedUserFilters,
    scopedUserQueryParams,
    usersForLabel,
  };
}
