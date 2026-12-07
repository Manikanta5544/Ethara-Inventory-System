// Tiny external store: is the API currently being retried because it may be waking up?
// Read with useSyncExternalStore so any component can show the status without prop drilling.
let waking = false;
const listeners = new Set();

export const serverStatus = {
  getSnapshot: () => waking,
  subscribe(listener) {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },
  setWaking(value) {
    if (value === waking) return;
    waking = value;
    listeners.forEach((listener) => listener());
  },
};
