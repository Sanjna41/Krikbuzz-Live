/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        midnight: "#080d18",
        surface: "#101827",
        card: "#151f30",
        lime: "#b7f34a",
        mist: "#9aa7b8",
        ink: "#f7f9fc",
      },
    },
  },
  plugins: [],
};
