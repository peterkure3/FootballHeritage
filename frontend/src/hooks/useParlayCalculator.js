import { useState } from "react";
import { toast } from "react-hot-toast";
import { tokenManager, API_BASE_URL } from "../utils/api";
import { parlayPayload } from "../utils/odds.mjs";

/**
 * Single Responsibility: Handle parlay calculation business logic
 * Open/Closed: Can be extended without modifying existing code
 */
export const useParlayCalculator = () => {
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null);

  const calculateParlay = async (bets, stake) => {
    // Validate inputs
    const validBets = bets.filter(bet => bet.team && bet.odds);
    if (validBets.length < 2) {
      toast.error("Please add at least 2 valid bets");
      return null;
    }

    if (stake <= 0) {
      toast.error("Stake must be greater than 0");
      return null;
    }

    setLoading(true);
    try {
      const payload = parlayPayload(validBets, stake);

      const response = await fetch(`${API_BASE_URL}/parlay/calculate`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${tokenManager.getToken()}`,
        },
        body: JSON.stringify(payload),
      });

      if (!response.ok) {
        let errorMessage = "Calculation failed";
        try {
          const errorData = await response.json();
          errorMessage = errorData.error?.message || errorData.message || errorMessage;
        } catch {
          // Response wasn't JSON, use status text
          errorMessage = response.statusText || errorMessage;
        }
        throw new Error(errorMessage);
      }

      const data = await response.json();
      setResult(data);
      toast.success("Parlay calculated successfully!");
      return data;
    } catch (error) {
      console.error("Calculation error:", error);
      toast.error(error.message || "Failed to calculate parlay");
      return null;
    } finally {
      setLoading(false);
    }
  };

  const saveParlay = async (bets, stake, name) => {
    if (!result) {
      toast.error("Calculate parlay first");
      return false;
    }

    try {
      const payload = { name, ...parlayPayload(bets, stake) };

      const response = await fetch(`${API_BASE_URL}/parlay/save`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${tokenManager.getToken()}`,
        },
        body: JSON.stringify(payload),
      });

      if (!response.ok) {
        const data = await response.json().catch(() => null);
        throw new Error(data?.error?.message || "Failed to save parlay");
      }

      toast.success("Parlay saved successfully!");
      return true;
    } catch (error) {
      toast.error(error.message || "Failed to save parlay");
      return false;
    }
  };

  return {
    loading,
    result,
    calculateParlay,
    saveParlay,
  };
};
