import { useEffect, useState } from "react";
import { Button } from "@/components/posui/Button";
import { Modal } from "@/components/posui/Modal";
import { useLanguage } from "@/contexts/LanguageContext";
import type { TranslateFn } from "@/lib/dashboard-api";
import type { RegosDefaultOption } from "@/types/settings";
import styles from "./Dashboard.module.css";

type Props = {
  open: boolean;
  onClose: () => void;
  users: RegosDefaultOption[];
  allUsers: boolean;
  selectedUserIds: number[];
  onApply: (value: { allUsers: boolean; userIds: number[] }) => void;
};

export function DashboardUsersModal({
  open,
  onClose,
  users,
  allUsers,
  selectedUserIds,
  onApply,
}: Props) {
  const { t } = useLanguage();
  const [draftAllUsers, setDraftAllUsers] = useState(allUsers);
  const [draftIds, setDraftIds] = useState<number[]>(selectedUserIds);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    setDraftAllUsers(allUsers);
    setDraftIds(selectedUserIds);
    setError("");
  }, [allUsers, open, selectedUserIds]);

  const toggleUser = (userId: number) => {
    setDraftAllUsers(false);
    setDraftIds((current) =>
      current.includes(userId)
        ? current.filter((id) => id !== userId)
        : [...current, userId],
    );
  };

  const handleSelectAll = () => {
    setDraftAllUsers(true);
    setDraftIds(users.map((user) => user.id));
  };

  const handleApply = () => {
    if (!draftAllUsers && draftIds.length === 0) {
      setError(t("dashboard.users.selectOneOrAll"));
      return;
    }
    const everySelected = draftIds.length === users.length && users.length > 0;
    onApply({
      allUsers: draftAllUsers || everySelected,
      userIds: draftAllUsers || everySelected ? users.map((user) => user.id) : draftIds,
    });
    onClose();
  };

  return (
    <Modal open={open} onClose={onClose} title={t("dashboard.usersModal.title")} size="md">
      <div className={styles.modalForm}>
        <label className={styles.checkRow}>
          <input
            type="checkbox"
            checked={draftAllUsers}
            onChange={(event) => {
              if (event.target.checked) {
                handleSelectAll();
              } else {
                setDraftAllUsers(false);
                setDraftIds([]);
              }
            }}
          />
          <span>{t("dashboard.users.all")}</span>
        </label>

        <div className={styles.checkList}>
          {users.map((user) => {
            const checked = draftAllUsers || draftIds.includes(user.id);
            return (
              <label key={user.id} className={styles.checkRow}>
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={() => {
                    if (draftAllUsers) {
                      setDraftAllUsers(false);
                      setDraftIds(
                        users.map((item) => item.id).filter((id) => id !== user.id),
                      );
                      return;
                    }
                    toggleUser(user.id);
                  }}
                />
                <span className={styles.checkLabel}>{user.name}</span>
              </label>
            );
          })}
          {users.length === 0 && (
            <div className={styles.emptyList}>{t("dashboard.users.noneAvailable")}</div>
          )}
        </div>

        {error && <div className={styles.fieldError}>{error}</div>}
        <div className={styles.modalActions}>
          <Button type="button" variant="secondary" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button type="button" onClick={handleApply}>
            {t("common.apply")}
          </Button>
        </div>
      </div>
    </Modal>
  );
}

export function formatUserFilterLabel(
  allUsers: boolean,
  selectedUserIds: number[],
  users: RegosDefaultOption[],
  t: TranslateFn,
): string {
  if (allUsers || (users.length > 0 && selectedUserIds.length === users.length)) {
    return t("dashboard.users.all");
  }
  if (selectedUserIds.length === 1) {
    const user = users.find((item) => item.id === selectedUserIds[0]);
    return user?.name ?? t("dashboard.users.one");
  }
  return t("dashboard.users.count", undefined, { n: selectedUserIds.length });
}
