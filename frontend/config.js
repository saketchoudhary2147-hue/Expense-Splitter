// Leave API_BASE_URL empty when FastAPI serves both the API and frontend (local & single-server deploy).
// For split deployment (frontend on Vercel, backend on Render), set this to your Render URL, e.g.:
// window.APP_CONFIG = { API_BASE_URL: "https://roorkeesplit-api.onrender.com" };
window.APP_CONFIG = {
  API_BASE_URL: "",
};
