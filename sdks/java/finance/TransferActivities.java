package io.temporal.tempo.finance;

import static io.temporal.tempo.finance.Services.accounts;
import static io.temporal.tempo.finance.Services.clearing;
import static io.temporal.tempo.finance.Services.ledger;
import static io.temporal.tempo.finance.Services.notices;

import io.temporal.activity.Activity;
import io.temporal.activity.ActivityExecutionContext;
import io.temporal.client.ActivityCompletionException;
import io.temporal.activity.ActivityInterface;
import io.temporal.activity.ActivityMethod;
import io.temporal.failure.ApplicationFailure;
import io.temporal.tempo.Settings;
import java.util.concurrent.ThreadLocalRandom;

@ActivityInterface
interface TransferActivities {
    @ActivityMethod(name = "hold_funds")
    void holdFunds(Transfer transfer);

    @ActivityMethod(name = "debit_account")
    String debitAccount(Transfer transfer);

    @ActivityMethod(name = "credit_account")
    String creditAccount(Transfer transfer);

    @ActivityMethod(name = "credit_payee_account")
    String creditPayeeAccount(Transfer transfer, String account);

    @ActivityMethod(name = "send_receipt")
    void sendReceipt(Transfer transfer);

    @ActivityMethod(name = "release_hold")
    void releaseHold(Transfer transfer);

    @ActivityMethod(name = "reverse_debit")
    void reverseDebit(Transfer transfer);

    @ActivityMethod(name = "post_ledger_entries")
    int postLedgerEntries(Transfer transfer, boolean heartbeats);
}

class CoreBankingTimeout extends RuntimeException {
    CoreBankingTimeout(String message) {
        super(message);
    }
}

class AccountNotFound extends RuntimeException {
    AccountNotFound(String message) {
        super(message);
    }
}

class TransferActivitiesImpl implements TransferActivities {
    // @tempo begin fn:hold_funds
    @Override
    public void holdFunds(Transfer transfer) {
        accounts.hold(transfer.payer(), transfer.total());
    }
    // @tempo end

    // @tempo begin fn:debit_account
    @Override
    public String debitAccount(Transfer transfer) {
        if (ThreadLocalRandom.current().nextDouble() < Settings.paymentFailureRate()) { // @tempo knob:payment_failure_rate
            throw new CoreBankingTimeout("core banking timeout"); // @tempo fail:debit_account
        }
        return accounts.debit(transfer.id(), transfer.total());
    }
    // @tempo end

    // @tempo begin fn:credit_account
    @Override
    public String creditAccount(Transfer transfer) {
        if (Settings.shipFails()) { // @tempo knob:ship_fails
            throw ApplicationFailure.newNonRetryableFailure( // @tempo fail:credit_account
                    "receiving bank rejected the credit", "CreditRejected");
        }
        return clearing.credit(transfer);
    }
    // @tempo end

    // @tempo begin fn:credit_payee_account
    @Override
    public String creditPayeeAccount(Transfer transfer, String account) {
        if (!clearing.accountExists(account)) {
            throw new AccountNotFound("the receiving bank has no account " + account); // @tempo fail:credit_payee_account
        }
        return clearing.credit(transfer);
    }
    // @tempo end

    // @tempo begin fn:send_receipt
    @Override
    public void sendReceipt(Transfer transfer) {
        notices.send(transfer.notifyAddress(), "Your transfer has been sent");
    }
    // @tempo end

    // @tempo begin fn:release_hold
    @Override
    public void releaseHold(Transfer transfer) {
        accounts.release(transfer.payer());
    }
    // @tempo end

    // @tempo begin fn:reverse_debit
    @Override
    public void reverseDebit(Transfer transfer) {
        accounts.reverse(transfer.id());
    }
    // @tempo end

    static final int UNITS = 8; // long enough to cancel, or kill the Worker, part-way

    // @tempo begin fn:post_ledger_entries
    /** Post the ledger entries one at a time. A retry resumes from the last heartbeat's details. */
    @Override
    public int postLedgerEntries(Transfer transfer, boolean heartbeats) {
        ActivityExecutionContext context = Activity.getExecutionContext();
        int posted = context.getHeartbeatDetails(Integer.class).orElse(0);
        try {
            while (posted < UNITS) {
                ledger.post(transfer, posted + 1);
                posted++;
                if (heartbeats) {
                    context.heartbeat(posted); // @tempo heartbeat
                }
            }
            return posted;
        // @tempo begin cancelled
        } catch (ActivityCompletionException e) {
            ledger.unpost(transfer, posted); // only reached through a heartbeat
            throw e; // @tempo fail:post_ledger_entries
        // @tempo end
        }
    }
    // @tempo end
}
