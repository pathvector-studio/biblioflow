import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { Collection, OpenAccessStatus, SavedSearch, SearchStatus, Tag } from "@/lib/types";

export function useOpenAccessStatus(enabled: boolean) {
  return useQuery({
    queryKey: ["open-access-status"],
    queryFn: () => api.get<OpenAccessStatus>("/papers/open-access/status"),
    enabled,
    retry: false,
    staleTime: 5 * 60_000,
  });
}

export function useTags(workspaceId: string) {
  return useQuery({
    queryKey: ["tags", workspaceId],
    queryFn: () => api.get<Tag[]>("/tags", { workspace_id: workspaceId }),
  });
}

export function useCollections(workspaceId: string) {
  return useQuery({
    queryKey: ["collections", workspaceId],
    queryFn: () => api.get<Collection[]>("/collections", { workspace_id: workspaceId }),
  });
}

export function useSavedSearches(workspaceId: string) {
  return useQuery({
    queryKey: ["saved-searches", workspaceId],
    queryFn: () => api.get<SavedSearch[]>(`/workspaces/${workspaceId}/saved-searches`),
  });
}

export function useSearchStatus(enabled: boolean) {
  return useQuery({
    queryKey: ["search-status"],
    queryFn: () => api.get<SearchStatus>("/search/status"),
    enabled,
    retry: false,
    staleTime: 5 * 60_000,
  });
}
