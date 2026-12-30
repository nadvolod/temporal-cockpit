package io.temporal.tempo.finance;

import io.temporal.tempo.Settings;
import java.util.Set;

/** Stand-ins for core banking, the clearing house and notices. Not shown on screen. */
final class Services {
    static final Ledger ledger = new Ledger();
    static final Accounts accounts = new Accounts();
    static final ClearingHouse clearing = new ClearingHouse();
    static final Notices notices = new Notices();

    private Services() {
    }

    static final class Accounts {
        void hold(String account, int amount) {
            Settings.work();
        }

        void release(String account) {
            Settings.work();
        }

        String debit(String transferId, int amount) {
            Settings.work();
            return "dbt_" + transferId;
        }

        void reverse(String transferId) {
            Settings.work();
        }
    }

    static final class ClearingHouse {
        static final Set<String> OPEN_ACCOUNTS = Set.of("40011837", "52209164", "61873320");

        boolean accountExists(String account) {
            Settings.work();
            return OPEN_ACCOUNTS.contains(account.strip());
        }

        String credit(Transfer transfer) {
            Settings.work();
            return "crd_" + transfer.id();
        }

        void screen(Transfer transfer) {
            Settings.work();
        }

        String settle(Transfer transfer) {
            Settings.work();
            return "stl_" + transfer.id();
        }
    }

    static final class Notices {
        void send(String to, String subject) {
            Settings.work();
        }
    }

    static final class Ledger {
        void post(Transfer transfer, int n) {
            Settings.work();
        }

        void unpost(Transfer transfer, int count) {
        }
    }
}
