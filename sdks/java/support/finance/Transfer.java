package io.temporal.cockpit.finance;

public record Transfer(String id, String payee, int total, String payer, String payeeAccount, String notifyAddress) {
    public Transfer withTotal(int newTotal) {
        return new Transfer(id, payee, newTotal, payer, payeeAccount, notifyAddress);
    }

    public String summary() {
        return "to " + payee;
    }
}
