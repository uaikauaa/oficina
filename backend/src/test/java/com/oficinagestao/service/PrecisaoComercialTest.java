package com.oficinagestao.service;

import com.oficinagestao.exception.BusinessException;
import java.math.BigDecimal;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import static org.junit.jupiter.api.Assertions.assertThrows;

class PrecisaoComercialTest {
    @ParameterizedTest
    @ValueSource(strings = {"0", "0.0010", "123.45000", "999999999.9990", "1E+8"})
    void aceitaQuantidadeRepresentavel(String entrada) {
        PrecisaoComercial.quantidade(new BigDecimal(entrada));
    }

    @ParameterizedTest
    @ValueSource(strings = {"-0.001", "0.0015", "0.0001", "1000000000"})
    void rejeitaQuantidadeNaoRepresentavel(String entrada) {
        assertThrows(BusinessException.class, () -> PrecisaoComercial.quantidade(new BigDecimal(entrada)));
    }

    @ParameterizedTest
    @ValueSource(strings = {"0", "0.010", "9999999999.990"})
    void aceitaCentavosRepresentaveis(String entrada) {
        PrecisaoComercial.monetario(new BigDecimal(entrada));
    }

    @ParameterizedTest
    @ValueSource(strings = {"-1", "0.001", "10000000000"})
    void rejeitaPrecoNaoRepresentavel(String entrada) {
        assertThrows(BusinessException.class, () -> PrecisaoComercial.monetario(new BigDecimal(entrada)));
    }
}
