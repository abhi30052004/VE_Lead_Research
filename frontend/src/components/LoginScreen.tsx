import React from "react";
import { type LoginResponse } from "../lib/api";
import { AuthFlipCard } from "./AuthFlipCard";

interface LoginScreenProps {
  sessionNotice?: string | null;
  onAuthenticated?: (result: { login: LoginResponse }) => void;
}

export const LoginScreen: React.FC<LoginScreenProps> = ({ sessionNotice, onAuthenticated }) => {
  return <AuthFlipCard initialMode="login" sessionNotice={sessionNotice} onAuthenticated={onAuthenticated} />;
};
