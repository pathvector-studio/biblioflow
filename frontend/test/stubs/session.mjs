import React, { createContext, useContext } from "react";

const DEFAULT_WORKSPACE = {
  id: "ws-personal",
  name: "Personal",
  slug: "personal",
  kind: "personal",
  role: "owner",
};

const DEFAULT_ME = {
  data: {
    user: { id: "u-1", email: "user@example.com", display_name: "Test User", is_admin: false },
    auth_method: "session",
    scopes: [],
  },
  isPending: false,
  isError: false,
  error: null,
};

const SessionCtx = createContext({
  workspaces: [DEFAULT_WORKSPACE],
  current: DEFAULT_WORKSPACE,
  setCurrentId: () => {},
  canEdit: true,
  me: DEFAULT_ME,
});

export function TestSessionProvider({ workspaces = [DEFAULT_WORKSPACE], current, me = DEFAULT_ME, children }) {
  const cur = current ?? workspaces[0];
  const value = {
    workspaces,
    current: cur,
    setCurrentId: () => {},
    canEdit: cur.role !== "viewer",
    me,
  };
  return React.createElement(SessionCtx.Provider, { value }, children);
}

export function WorkspaceProvider({ workspaces, children }) {
  return React.createElement(TestSessionProvider, { workspaces }, children);
}

export function useWorkspace() {
  const { workspaces, current, setCurrentId, canEdit } = useContext(SessionCtx);
  return { workspaces, current, setCurrentId, canEdit };
}

export function useWorkspaceRole(workspaceId) {
  const { workspaces } = useContext(SessionCtx);
  const role = workspaces.find((w) => w.id === workspaceId)?.role;
  return { canEdit: role === "owner" || role === "editor", isOwner: role === "owner" };
}

export function useMe() {
  return useContext(SessionCtx).me;
}
