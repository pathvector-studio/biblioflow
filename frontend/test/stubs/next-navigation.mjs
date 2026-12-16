let state = {
  pathname: "/library",
  search: "",
};

export function __setNav(next) {
  state = {
    pathname: next.pathname ?? "/library",
    search: next.search ?? "",
  };
}

export function __resetNav() {
  state = { pathname: "/library", search: "" };
}

export function usePathname() {
  return state.pathname;
}

export function useSearchParams() {
  return new URLSearchParams(state.search);
}

export function useRouter() {
  return {
    push: () => {},
    replace: () => {},
    refresh: () => {},
    back: () => {},
    forward: () => {},
    prefetch: () => {},
  };
}
