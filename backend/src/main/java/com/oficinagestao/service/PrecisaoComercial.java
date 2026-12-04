package com.oficinagestao.service;

import com.oficinagestao.exception.BusinessException;
import java.math.BigDecimal;

final class PrecisaoComercial {
    private PrecisaoComercial() {}

    static void quantidade(BigDecimal valor) {
        validar(valor, 3, "quantidade ou saldo");
    }

    static void monetario(BigDecimal valor) {
        validar(valor, 2, "valor monetário");
    }

    private static void validar(BigDecimal valor, int escala, String campo) {
        if (valor == null) return;
        BigDecimal normalizado = valor.stripTrailingZeros();
        if (valor.signum() < 0 || normalizado.scale() > escala
                || (long) normalizado.precision() - normalizado.scale() > 12 - escala) {
            throw new BusinessException("O campo " + campo + " deve ser não negativo e representável em NUMERIC(12,"
                    + escala + ").");
        }
    }
}
