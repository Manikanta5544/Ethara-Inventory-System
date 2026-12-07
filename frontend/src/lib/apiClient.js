import axios from "axios";
import {
  SERVER_UNREACHABLE_MESSAGE,
  isTransientFailure,
  retryDelay,
} from "./coldStart";
import { serverStatus } from "./serverStatus";

const apiClient = axios.create({
  baseURL: import.meta.env.VITE_API_URL ?? "/api/v1",
  headers: { "Content-Type": "application/json" },
  // Long enough for one wake-up attempt; coldStart.js retries reads after this.
  timeout: 20000,
});

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

apiClient.interceptors.response.use(
  (response) => {
    serverStatus.setWaking(false);
    return response;
  },
  async (error) => {
    // Reads that fail because the server is waking up are retried with backoff.
    if (isTransientFailure(error)) {
      const attempt = error.config.__retryCount ?? 0;
      const delay = retryDelay(attempt);
      if (delay !== null) {
        error.config.__retryCount = attempt + 1;
        serverStatus.setWaking(true);
        await sleep(delay);
        return apiClient(error.config);
      }
    }

    serverStatus.setWaking(false);
    const data = error.response?.data;

    error.userMessage = !error.response
      ? SERVER_UNREACHABLE_MESSAGE
      : data?.message ??
        data?.err_message ??
        data?.detail ??
        data?.details?.message ??
        error.message ??
        "An unexpected error occurred.";

    return Promise.reject(error);
  }
);

export default apiClient;
