import React from "react";
import { useNavigate } from "react-router-dom";
import { AuthFlipCard } from "../components/AuthFlipCard";

export const RegisterPage: React.FC = () => {
  const navigate = useNavigate();
  return <AuthFlipCard initialMode="register" onAuthenticated={() => navigate("/", { replace: true })} />;
};
