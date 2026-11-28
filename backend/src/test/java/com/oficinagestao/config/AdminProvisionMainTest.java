package com.oficinagestao.config;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertThrows;

class AdminProvisionMainTest {
    @Test
    void provisioningAcceptsOnlyVerifiedTlsAndApprovedJavaFactory() {
        String base = "jdbc:postgresql://db.example.invalid/oficina?sslmode=verify-full";
        assertDoesNotThrow(() -> AdminProvisionMain.validateDestination(base));
        assertDoesNotThrow(() -> AdminProvisionMain.validateDestination(
                base + "&sslfactory=org.postgresql.ssl.DefaultJavaSSLFactory"));
        for (String suffix : new String[] {
                "&sslmode=verify-full", "&%73slmode=disable", "&ssl=on", "&service=other",
                "&sslfactory=org.postgresql.ssl.NonValidatingFactory", "&sslhostnameverifier=unsafe.Verifier",
                "&sslrootcert=/tmp/other.crt", "&channelBinding=disable", "&password=hidden", "&"
        }) {
            assertThrows(IllegalArgumentException.class, () -> AdminProvisionMain.validateDestination(base + suffix));
        }
        assertThrows(IllegalArgumentException.class, () -> AdminProvisionMain.validateDestination(
                "jdbc:postgresql://db.example.invalid/oficina?ssl=on"));
        assertThrows(IllegalArgumentException.class, () -> AdminProvisionMain.validateDestination(base + "#fragment"));
    }
}
